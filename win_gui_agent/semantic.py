# -*- coding: utf-8 -*-
"""High-level semantic UI controls (ComboBox, CheckBox, Table/Grid, File Dialogs) and Win32 Clipboard."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import pathlib
import time
from typing import Any

import uiautomation as auto

from win_gui_agent.grounding import _find_live_uia_node, click_grounded_element, collect_elements, resolve_element
from win_gui_agent.vision import crop_window_region, run_windows_ocr
from win_gui_agent.win32_backend import (
    SMTO_ABORTIFHUNG,
    WM_COMMAND,
    bm_click_timeout,
    capture_window_image,
    enum_all_windows,
    get_class_name,
    list_child_controls,
    norm_label,
    type_into,
    u32,
)

k32 = ctypes.windll.kernel32

# Win32 Clipboard signatures (64-bit safe)
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

u32.OpenClipboard.argtypes = [wt.HWND]
u32.OpenClipboard.restype = wt.BOOL
u32.CloseClipboard.argtypes = []
u32.CloseClipboard.restype = wt.BOOL
u32.EmptyClipboard.argtypes = []
u32.EmptyClipboard.restype = wt.BOOL
u32.GetClipboardData.argtypes = [wt.UINT]
u32.GetClipboardData.restype = wt.HANDLE
u32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
u32.SetClipboardData.restype = wt.HANDLE
u32.GetParent.argtypes = [wt.HWND]
u32.GetParent.restype = wt.HWND
u32.GetDlgCtrlID.argtypes = [wt.HWND]
u32.GetDlgCtrlID.restype = ctypes.c_int

k32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
k32.GlobalAlloc.restype = wt.HGLOBAL
k32.GlobalLock.argtypes = [wt.HGLOBAL]
k32.GlobalLock.restype = ctypes.c_void_p
k32.GlobalUnlock.argtypes = [wt.HGLOBAL]
k32.GlobalUnlock.restype = wt.BOOL
k32.GlobalFree.argtypes = [wt.HGLOBAL]
k32.GlobalFree.restype = wt.HGLOBAL

BM_GETCHECK = 0x00F0
BST_CHECKED = 0x0001
CB_SETCURSEL = 0x014E
CB_SELECTSTRING = 0x014D
CB_FINDSTRINGEXACT = 0x0158
CBN_SELCHANGE = 1
LB_SETCURSEL = 0x0186
LB_SELECTSTRING = 0x018C
LB_FINDSTRINGEXACT = 0x01A2
LBN_SELCHANGE = 1


# ---------------------------------------------------------------------------
# Pure Win32 Clipboard (zero external deps)
# ---------------------------------------------------------------------------
def _open_clipboard_retry(retries: int = 8, delay_s: float = 0.03) -> None:
    for i in range(max(1, retries)):
        if u32.OpenClipboard(None):
            return
        if i + 1 < retries:
            time.sleep(delay_s)
    raise RuntimeError("Falha ao abrir a area de transferencia do Windows.")


def clipboard_get() -> str:
    """Read current Unicode text from the Windows clipboard."""
    _open_clipboard_retry()
    try:
        h = u32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        ptr = k32.GlobalLock(h)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


def clipboard_set(text: str) -> dict[str, Any]:
    """Write Unicode text into the Windows clipboard."""
    data = (str(text) + "\x00").encode("utf-16-le")
    _open_clipboard_retry()
    try:
        u32.EmptyClipboard()
        h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            raise MemoryError("GlobalAlloc falhou para clipboard.")
        ptr = k32.GlobalLock(h)
        if not ptr:
            k32.GlobalFree(h)
            raise RuntimeError("GlobalLock falhou para clipboard.")
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            k32.GlobalUnlock(h)
        if not u32.SetClipboardData(CF_UNICODETEXT, h):
            k32.GlobalFree(h)
            raise RuntimeError("SetClipboardData falhou.")
        return {"ok": True, "length": len(text)}
    finally:
        u32.CloseClipboard()


# ---------------------------------------------------------------------------
# Idempotent CheckBox Control
# ---------------------------------------------------------------------------
def set_checkbox(parent_hwnd: int, el: dict[str, Any], checked: bool = True) -> dict[str, Any]:
    """Idempotently set a CheckBox to checked/unchecked (only toggles if state differs)."""
    hwnd = int(el.get("hwnd") or 0)
    node = _find_live_uia_node(parent_hwnd, el)
    current: bool | None = None

    if node is not None:
        try:
            tp = node.GetTogglePattern()
            if tp is not None:
                current = int(tp.ToggleState) == 1
                if current == bool(checked):
                    return {"changed": False, "checked": bool(checked), "method": "uia_already_set"}
                tp.Toggle()
                time.sleep(0.1)
                after = int(tp.ToggleState) == 1
                return {"changed": True, "checked": after, "expected": bool(checked), "method": "uia_toggle"}
        except Exception:  # noqa: BLE001
            pass

    if hwnd:
        res = ctypes.c_size_t()
        if u32.SendMessageTimeoutW(hwnd, BM_GETCHECK, 0, 0, SMTO_ABORTIFHUNG, 300, ctypes.byref(res)):
            current = (int(res.value) & BST_CHECKED) == BST_CHECKED
            if current == bool(checked):
                return {"changed": False, "checked": bool(checked), "method": "win32_already_set"}
        bm_click_timeout(hwnd, timeout_ms=500)
        time.sleep(0.1)
        res2 = ctypes.c_size_t()
        u32.SendMessageTimeoutW(hwnd, BM_GETCHECK, 0, 0, SMTO_ABORTIFHUNG, 300, ctypes.byref(res2))
        after = (int(res2.value) & BST_CHECKED) == BST_CHECKED
        return {"changed": True, "checked": after, "expected": bool(checked), "method": "win32_bm_click"}

    click_grounded_element(parent_hwnd, el, how=f"ref:{el.get('ref')}", input_mode="auto")
    return {"changed": True, "checked": bool(checked), "method": "fallback_click"}


# ---------------------------------------------------------------------------
# ComboBox / ListBox Option Selection
# ---------------------------------------------------------------------------
def select_option(parent_hwnd: int, el: dict[str, Any], option_text: str) -> dict[str, Any]:
    """Select an option in a ComboBox or ListBox via Win32 CB/LB messages, UIA patterns, or type fallback."""
    hwnd = int(el.get("hwnd") or 0)
    cls_l = (el.get("cls") or (get_class_name(hwnd) if hwnd else "")).lower()

    # 1. Native Win32 ComboBox
    if hwnd and "combo" in cls_l:
        buf = ctypes.create_unicode_buffer(option_text)
        res = ctypes.c_size_t()
        ok = u32.SendMessageTimeoutW(
            hwnd, CB_FINDSTRINGEXACT, -1, ctypes.addressof(buf), SMTO_ABORTIFHUNG, 400, ctypes.byref(res)
        )
        idx = ctypes.c_ssize_t(res.value).value if ok else -1
        if idx < 0:
            ok = u32.SendMessageTimeoutW(
                hwnd, CB_SELECTSTRING, -1, ctypes.addressof(buf), SMTO_ABORTIFHUNG, 400, ctypes.byref(res)
            )
            idx = ctypes.c_ssize_t(res.value).value if ok else -1
        if idx >= 0:
            u32.SendMessageTimeoutW(hwnd, CB_SETCURSEL, idx, 0, SMTO_ABORTIFHUNG, 400, ctypes.byref(res))
            parent = u32.GetParent(hwnd) or parent_hwnd
            ctrl_id = u32.GetDlgCtrlID(hwnd)
            u32.PostMessageW(parent, WM_COMMAND, (CBN_SELCHANGE << 16) | (ctrl_id & 0xFFFF), hwnd)
            return {"selected": option_text, "index": idx, "method": "win32_cb_setcursel", "hwnd": hwnd}

    # 2. Native Win32 ListBox
    if hwnd and "listbox" in cls_l:
        buf = ctypes.create_unicode_buffer(option_text)
        res = ctypes.c_size_t()
        ok = u32.SendMessageTimeoutW(
            hwnd, LB_FINDSTRINGEXACT, -1, ctypes.addressof(buf), SMTO_ABORTIFHUNG, 400, ctypes.byref(res)
        )
        idx = ctypes.c_ssize_t(res.value).value if ok else -1
        if idx < 0:
            ok = u32.SendMessageTimeoutW(
                hwnd, LB_SELECTSTRING, -1, ctypes.addressof(buf), SMTO_ABORTIFHUNG, 400, ctypes.byref(res)
            )
            idx = ctypes.c_ssize_t(res.value).value if ok else -1
        if idx >= 0:
            u32.SendMessageTimeoutW(hwnd, LB_SETCURSEL, idx, 0, SMTO_ABORTIFHUNG, 400, ctypes.byref(res))
            parent = u32.GetParent(hwnd) or parent_hwnd
            ctrl_id = u32.GetDlgCtrlID(hwnd)
            u32.PostMessageW(parent, WM_COMMAND, (LBN_SELCHANGE << 16) | (ctrl_id & 0xFFFF), hwnd)
            return {"selected": option_text, "index": idx, "method": "win32_lb_setcursel", "hwnd": hwnd}

    # 3. UIA Expand + SelectionItemPattern
    node = _find_live_uia_node(parent_hwnd, el)
    if node is not None:
        try:
            exp = node.GetExpandCollapsePattern()
            if exp is not None:
                exp.Expand()
                time.sleep(0.2)
        except Exception:  # noqa: BLE001
            pass
        needle = norm_label(option_text)
        try:
            root = auto.ControlFromHandle(parent_hwnd)
            for item in [*node.GetChildren(), *root.GetChildren()]:
                for cand in [item, *item.GetChildren()]:
                    if cand.ControlTypeName in ("ListItemControl", "MenuItemControl", "TreeItemControl"):
                        if norm_label(cand.Name or "") == needle or needle in norm_label(cand.Name or ""):
                            try:
                                cand.GetSelectionItemPattern().Select()
                                return {"selected": cand.Name, "method": "uia_select_option"}
                            except Exception:  # noqa: BLE001
                                cand.GetInvokePattern().Invoke()
                                return {"selected": cand.Name, "method": "uia_invoke_option"}
        except Exception:  # noqa: BLE001
            pass

    # 4. Fallback: type into combo edit + press Enter
    if hwnd:
        res = type_into(hwnd, text=option_text, clear=True, mode="char", press_enter=True)
        return {"selected": option_text, "method": "type_enter_fallback", "detail": res}
    raise RuntimeError(f"Nao foi possivel selecionar a opcao {option_text!r} no controle.")


# ---------------------------------------------------------------------------
# Structured Table / Grid Reader (UIA Table/List + OCR Row-Clustering Fallback)
# ---------------------------------------------------------------------------
def _cluster_ocr_into_rows(ocr_result: dict[str, Any], row_band_px: int = 12, col_gap_px: int = 20) -> list[list[str]]:
    words: list[dict[str, Any]] = []
    for ln in ocr_result.get("lines") or []:
        for wd in ln.get("words") or []:
            words.append(wd)
    if not words:
        return []
    words.sort(key=lambda w: (w["center"][1], w["rect"][0]))
    row_buckets: list[list[dict[str, Any]]] = []
    for wd in words:
        if not row_buckets or abs(wd["center"][1] - row_buckets[-1][0]["center"][1]) > row_band_px:
            row_buckets.append([wd])
        else:
            row_buckets[-1].append(wd)

    rows: list[list[str]] = []
    for bucket in row_buckets:
        bucket.sort(key=lambda w: w["rect"][0])
        cells: list[str] = []
        cur_words = [str(bucket[0]["text"])]
        prev_x2 = int(bucket[0]["rect"][2])
        for wd in bucket[1:]:
            gap = int(wd["rect"][0]) - prev_x2
            if gap >= col_gap_px:
                cells.append(" ".join(cur_words))
                cur_words = [str(wd["text"])]
            else:
                cur_words.append(str(wd["text"]))
            prev_x2 = max(prev_x2, int(wd["rect"][2]))
        cells.append(" ".join(cur_words))
        rows.append(cells)
    return rows


def read_table(
    parent_hwnd: int,
    el: dict[str, Any] | None = None,
    use_ocr_fallback: bool = True,
    max_rows: int = 100,
) -> dict[str, Any]:
    """Read structured headers & rows from a UIA DataGrid/Table/ListView or owner-drawn grid via OCR clustering."""
    headers: list[str] = []
    rows: list[list[str]] = []

    target_node = _find_live_uia_node(parent_hwnd, el) if el is not None else None
    if target_node is None:
        try:
            root = auto.ControlFromHandle(parent_hwnd)
            for ch in root.GetChildren():
                if ch.ControlTypeName in ("DataGridControl", "TableControl", "ListControl"):
                    target_node = ch
                    break
        except Exception:  # noqa: BLE001
            target_node = None

    if target_node is not None:
        try:
            for ch in target_node.GetChildren():
                ct = ch.ControlTypeName
                if ct == "HeaderControl":
                    for hitem in ch.GetChildren():
                        if (hitem.Name or "").strip():
                            headers.append(hitem.Name.strip())
                elif ct in ("DataItemControl", "ListItemControl"):
                    if len(rows) >= max_rows:
                        break
                    cells = [str((c.Name or "").strip()) for c in ch.GetChildren() if (c.Name or "").strip()]
                    if not cells and (ch.Name or "").strip():
                        cells = [ch.Name.strip()]
                    if cells:
                        rows.append(cells)
        except Exception:  # noqa: BLE001
            pass

    if rows or headers:
        return {"source": "uia", "headers": headers, "rows": rows, "row_count": len(rows)}

    if use_ocr_fallback:
        _, _, img = capture_window_image(parent_hwnd, crop_dwm=True)
        if el is not None and el.get("rel_rect"):
            img, _ = crop_window_region(img, el["rel_rect"], zoom=1.0)
        ocr_res = run_windows_ocr(img, lang="auto")
        clustered = _cluster_ocr_into_rows(ocr_res)
        hdr = clustered[0] if len(clustered) >= 2 else []
        body = clustered[1 : max_rows + 1] if len(clustered) >= 2 else clustered[:max_rows]
        return {"source": "ocr", "headers": hdr, "rows": body, "row_count": len(body)}

    return {"source": "none", "headers": [], "rows": [], "row_count": 0}


# ---------------------------------------------------------------------------
# Standard Windows File Open/Save Dialog (#32770)
# ---------------------------------------------------------------------------
def handle_file_dialog(
    pids: set[int],
    file_path: str | pathlib.Path,
    confirm_button: str | None = None,
) -> dict[str, Any]:
    """Fill and confirm a standard Windows #32770 Open/Save file dialog."""
    resolved = str(pathlib.Path(file_path).resolve())
    wins = [w for w in enum_all_windows(pids=pids) if w["cls"] == "#32770"]
    if not wins:
        raise RuntimeError("Nenhum dialogo padrao de arquivo (#32770) aberto para a sessao.")

    dlg = wins[0]
    dlg_hwnd = dlg["hwnd"]
    children = list_child_controls(dlg_hwnd, visible_only=True)

    # Locate filename Edit control (classic Windows file dialog uses control ID 1148 or Edit inside ComboBox)
    edit_hwnd = None
    for ch in children:
        if ch["cls"].lower() == "edit" and u32.GetDlgCtrlID(ch["hwnd"]) == 1148:
            edit_hwnd = ch["hwnd"]
            break
    if edit_hwnd is None:
        edits = [ch for ch in children if ch["cls"].lower() == "edit"]
        if edits:
            edit_hwnd = edits[-1]["hwnd"]
    if edit_hwnd is None:
        raise RuntimeError("Campo Edit do nome de arquivo nao encontrado no dialogo #32770.")

    type_res = type_into(edit_hwnd, text=resolved, clear=True, mode="settext", press_enter=False)
    time.sleep(0.15)

    elements, _, _ = collect_elements(dlg_hwnd, max_depth=4, max_nodes=80)
    candidates = [confirm_button] if confirm_button else ["Abrir", "Salvar", "Open", "Save", "OK"]
    clicked = None
    for btn_name in candidates:
        if not btn_name:
            continue
        try:
            el, how = resolve_element(elements, name=btn_name, control_type="Button")
            clicked = click_grounded_element(dlg_hwnd, el, how, input_mode="auto")
            break
        except RuntimeError:
            continue

    if clicked is None:
        # Fallback: press ENTER in the filename edit control
        type_into(edit_hwnd, text="", clear=False, mode="char", press_enter=True)
        clicked = {"method": "enter_fallback"}

    return {
        "dialog": dlg,
        "file_path": resolved,
        "edit_hwnd": edit_hwnd,
        "type_detail": type_res,
        "confirm_detail": clicked,
    }
