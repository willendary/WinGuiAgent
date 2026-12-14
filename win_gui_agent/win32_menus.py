# -*- coding: utf-8 -*-
"""Window management and Win32 HMENU / #32768 / UIA menu inspection & invocation (extracted from win32_backend)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import time
from typing import Any

import uiautomation as auto

from win_gui_agent.errors import ElementNotFoundError, InvalidArgumentError, PolicyDeniedError


def manage_window(
    hwnd: int,
    action: str,
    x: int | None = None,
    y: int | None = None,
    w: int | None = None,
    h: int | None = None,
    no_steal: bool = False,
) -> dict[str, Any]:
    from win_gui_agent import win32_backend as wb

    act = action.strip().lower()
    l, t, r, b = wb.get_rect(hwnd)
    cur_w, cur_h = r - l, b - t
    if act == "maximize":
        wb.u32.ShowWindow(hwnd, wb.SW_SHOWMAXIMIZED)
    elif act == "minimize":
        wb.u32.ShowWindow(hwnd, wb.SW_SHOWMINIMIZED)
    elif act == "restore":
        wb.u32.ShowWindow(hwnd, wb.SW_SHOWNOACTIVATE if (no_steal and not wb.is_on_isolated_desktop()) else wb.SW_RESTORE)
    elif act == "focus":
        if no_steal and not wb.is_on_isolated_desktop():
            raise PolicyDeniedError(
                "Acao window(action='focus') bloqueada por no_steal=True no desktop principal.",
                hint="Use isolated_desktop=True, sandbox='windows_sandbox', ou passe no_steal=False explicitamente.",
            )
        wb.u32.ShowWindow(hwnd, wb.SW_RESTORE)
        wb.u32.SetForegroundWindow(hwnd)
        wb.focus_window_control(hwnd, no_steal=False)
    elif act == "close":
        wb.u32.PostMessageW(hwnd, wb.WM_CLOSE, 0, 0)
    elif act in ("move", "resize", "bounds"):
        nx = l if x is None else int(x)
        ny = t if y is None else int(y)
        nw = cur_w if w is None else max(100, int(w))
        nh = cur_h if h is None else max(80, int(h))
        wb.u32.ShowWindow(hwnd, wb.SW_SHOWNOACTIVATE if (no_steal and not wb.is_on_isolated_desktop()) else wb.SW_SHOWNORMAL)
        wb.u32.MoveWindow(hwnd, nx, ny, nw, nh, True)
    else:
        raise InvalidArgumentError(
            f"Acao de janela desconhecida: {action!r}. Use maximize, minimize, restore, focus, close, move, resize ou bounds."
        )
    time.sleep(0.15)
    nl, nt, nr, nb = wb.get_rect(hwnd)
    return {
        "action": act,
        "hwnd": hwnd,
        "rect": [nl, nt, nr, nb],
        "w": nr - nl,
        "h": nb - nt,
    }


def _enum_pids_windows_by_cls(pids: set[int], target_cls: str) -> list[int]:
    from win_gui_agent import win32_backend as wb

    hwnds: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        wpid = wt.DWORD()
        wb.u32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if int(wpid.value) in pids and wb.get_class_name(hwnd) == target_cls:
            hwnds.append(int(hwnd))
        return True

    wb.u32.EnumWindows(cb, 0)
    return hwnds


def _walk_hmenu(hmenu: int, prefix: str = "", out: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    from win_gui_agent import win32_backend as wb

    if out is None:
        out = []
    if not hmenu:
        return out
    count = wb.u32.GetMenuItemCount(hmenu)
    for pos in range(max(0, count)):
        buf = ctypes.create_unicode_buffer(256)
        n = wb.u32.GetMenuStringW(hmenu, pos, buf, 256, wb.MF_BYPOSITION)
        raw_label = buf.value if n > 0 else ""
        label = raw_label.replace("&", "").split("\t", 1)[0].strip()
        if not label:
            continue
        path = f"{prefix} > {label}" if prefix else label
        state = wb.u32.GetMenuState(hmenu, pos, wb.MF_BYPOSITION)
        enabled = not bool(state & (wb.MF_GRAYED | wb.MF_DISABLED))
        sub = wb.u32.GetSubMenu(hmenu, pos)
        item_id = int(wb.u32.GetMenuItemID(hmenu, pos))
        if sub:
            out.append({"path": path, "label": label, "id": None, "enabled": enabled, "has_submenu": True, "source": "hmenu"})
            _walk_hmenu(sub, prefix=path, out=out)
        else:
            out.append({"path": path, "label": label, "id": item_id, "enabled": enabled, "has_submenu": False, "source": "hmenu"})
    return out


def _list_uia_menu_items(hwnd: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        root = auto.ControlFromHandle(hwnd)
        for ch in root.GetChildren():
            if ch.ControlTypeName in ("MenuBarControl", "MenuControl"):
                for mi in ch.GetChildren():
                    nm = (mi.Name or "").strip()
                    if nm:
                        items.append(
                            {
                                "path": nm,
                                "label": nm,
                                "id": None,
                                "enabled": bool(mi.IsEnabled),
                                "has_submenu": False,
                                "source": "uia",
                            }
                        )
    except Exception:  # noqa: BLE001
        pass
    return items


def list_menu_items(hwnd: int) -> list[dict[str, Any]]:
    """Enumerate Win32 HMENU items for #32768 popup or window MainMenu, falling back to UIA MenuBar."""
    from win_gui_agent import win32_backend as wb

    cls = wb.get_class_name(hwnd)
    if cls == "#32768":
        res = ctypes.c_size_t()
        ok = wb.u32.SendMessageTimeoutW(hwnd, wb.MN_GETHMENU, 0, 0, wb.SMTO_ABORTIFHUNG, 1500, ctypes.byref(res))
        hmenu = int(res.value) if ok else 0
    else:
        hmenu = int(wb.u32.GetMenu(hwnd) or 0)
    items = _walk_hmenu(hmenu)
    if items:
        return items
    return _list_uia_menu_items(hwnd)


def match_menu_item(items: list[dict[str, Any]], path: str) -> dict[str, Any]:
    """Find a clickable menu item by exact or partial normalized path."""
    from win_gui_agent import win32_backend as wb

    needle = " > ".join(wb.norm_label(part) for part in path.split(">") if part.strip())
    if not needle:
        raise InvalidArgumentError("Caminho do menu vazio.")
    actionable = [
        it
        for it in items
        if not it.get("has_submenu")
        and (it.get("source") == "uia" or it.get("id") not in (None, 0xFFFFFFFF, -1))
    ]
    for it in actionable:
        if wb.norm_label(it["path"]) == needle:
            return it
    for it in actionable:
        if wb.norm_label(it["label"]) == needle:
            return it
    for it in actionable:
        if needle in wb.norm_label(it["path"]):
            return it
    raise ElementNotFoundError(
        f"Item de menu {path!r} nao encontrado. Disponiveis: {[it['path'] for it in actionable[:25]]}",
        details={"requested_path": path, "available": [it["path"] for it in actionable[:25]]},
    )


def invoke_menu_item(pids: set[int] | int, hwnd: int, path: str) -> dict[str, Any]:
    """Invoke a Win32/Delphi menu item by WM_COMMAND or fallback to UIA MenuItem Expand/Invoke."""
    from win_gui_agent import win32_backend as wb

    pid_set = wb.get_process_tree_pids(pids) if isinstance(pids, int) else set(pids)
    items = list_menu_items(hwnd)
    item = match_menu_item(items, path)
    if not item["enabled"]:
        raise ElementNotFoundError(f"Item de menu desabilitado: {item['path']!r}", retryable=False)

    if item.get("source") == "uia":
        root = auto.ControlFromHandle(hwnd)
        parts = [wb.norm_label(p) for p in path.split(">") if p.strip()]
        cur = root
        for part in parts:
            found = None
            for node in cur.GetChildren():
                if node.ControlTypeName in ("MenuBarControl", "MenuControl"):
                    for mi in node.GetChildren():
                        if wb.norm_label(mi.Name or "") == part:
                            found = mi
                            break
                elif wb.norm_label(node.Name or "") == part:
                    found = node
                if found:
                    break
            if not found:
                raise ElementNotFoundError(f"Item UIA de menu nao encontrado: {part!r}")
            try:
                found.GetExpandCollapsePattern().Expand()
                time.sleep(0.15)
            except Exception:  # noqa: BLE001
                found.GetInvokePattern().Invoke()
            cur = found
        return {"method": "uia_menu", "source_cls": wb.get_class_name(hwnd), "item": item}

    cls = wb.get_class_name(hwnd)
    targets: list[int] = []
    if cls == "#32768":
        owner = int(wb.u32.GetWindow(hwnd, wb.GW_OWNER) or 0)
        util_wins = _enum_pids_windows_by_cls(pid_set, "TPUtilWindow")
        for candidate in [*util_wins, owner]:
            if candidate and candidate not in targets:
                targets.append(candidate)
        wb.u32.PostMessageW(hwnd, wb.WM_KEYDOWN, wb.VK_MAP["ESC"], 0)
        wb.u32.PostMessageW(hwnd, wb.WM_KEYUP, wb.VK_MAP["ESC"], 0xC0000001)
        time.sleep(0.08)
    else:
        targets = [hwnd]

    for tgt in targets:
        wb.u32.PostMessageW(tgt, wb.WM_COMMAND, int(item["id"]), 0)

    return {
        "method": "win32_wm_command",
        "source_cls": cls,
        "item": item,
        "targets": targets,
    }
