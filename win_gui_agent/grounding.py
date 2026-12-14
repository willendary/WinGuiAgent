# -*- coding: utf-8 -*-
"""Unified Win32 + UIA Element Grounding Registry (Set-of-Mark refs) and Smart Action Dispatcher."""
from __future__ import annotations

import time
from typing import Any

import uiautomation as auto

from win_gui_agent.errors import ElementNotFoundError, InvalidArgumentError
from win_gui_agent.win32_backend import (
    bm_click_timeout,
    capture_window_image,
    click_at_screen,
    enum_all_windows,
    get_class_name,
    get_rect,
    get_visual_rect,
    list_child_controls,
    norm_label,
    resolve_deepest_child_at_window_point,
    type_into,
)

INTERACTIVE_UIA_TYPES = {
    "ButtonControl",
    "CheckBoxControl",
    "ComboBoxControl",
    "DataItemControl",
    "DocumentControl",
    "EditControl",
    "HeaderItemControl",
    "HyperlinkControl",
    "ListItemControl",
    "MenuItemControl",
    "RadioButtonControl",
    "SliderControl",
    "SpinnerControl",
    "SplitButtonControl",
    "TabItemControl",
    "TreeItemControl",
}

CONTAINER_UIA_TYPES = {
    "PaneControl",
    "GroupControl",
    "WindowControl",
    "CustomControl",
    "ToolBarControl",
    "TitleBarControl",
    "MenuBarControl",
    "TabControl",
    "ListControl",
    "TreeControl",
    "DataGridControl",
    "TableControl",
    "ScrollBarControl",
}


def _rect_iou(a: list[int], b: list[int]) -> float:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / float(area_a + area_b - inter)


_VALUE_PATTERN_TYPES = {
    "EditControl",
    "ComboBoxControl",
    "DocumentControl",
    "SpinnerControl",
}


def _safe_uia_value(node: Any, control_type: str = "") -> str:
    try:
        if getattr(node, "IsPassword", False):
            return "***"
        if control_type and control_type not in _VALUE_PATTERN_TYPES:
            return ""
        vp = node.GetValuePattern()
        if vp is not None:
            return str(vp.Value or "")
    except Exception:  # noqa: BLE001
        pass
    return ""


def _propagate_password_masks(
    merged: list[dict[str, Any]],
    win32_children: list[dict[str, Any]],
    uia_lines: list[str],
) -> None:
    """Propagate is_password=True & '***' masking to parent wrappers (e.g. DevExpress TcxTextEdit)."""
    pw_rects: list[list[int]] = []
    for el in merged:
        if el.get("is_password") and el.get("rect"):
            pw_rects.append(el["rect"])
    for c in win32_children:
        if c.get("is_password") and c.get("rect"):
            pw_rects.append(c["rect"])
    if not pw_rects:
        return

    leaked_texts: set[str] = set()
    for el in merged:
        if el.get("is_password"):
            el["name"] = "***"
            el["text"] = "***"
            continue
        r = el.get("rect")
        if not r or len(r) != 4:
            continue
        ew = max(1, r[2] - r[0])
        eh = max(1, r[3] - r[1])
        ea = ew * eh
        for pr in pw_rects:
            pw = max(1, pr[2] - pr[0])
            ph = max(1, pr[3] - pr[1])
            pa = pw * ph
            # Wrapper strictly or tightly enclosing the password edit (e.g. TcxTextEdit around TcxCustomInnerTextEdit)
            if (
                r[0] <= pr[0] + 4
                and r[1] <= pr[1] + 4
                and r[2] >= pr[2] - 4
                and r[3] >= pr[3] - 4
                and (pr[0] - r[0]) <= 24
                and (pr[1] - r[1]) <= 24
                and (r[2] - pr[2]) <= 28
                and (r[3] - pr[3]) <= 24
                and ea <= pa * 3.0
            ):
                for key in ("name", "text"):
                    val = str(el.get(key) or "").strip()
                    if val and val != "***":
                        leaked_texts.add(val)
                el["is_password"] = True
                el["name"] = "***"
                el["text"] = "***"
                break

    if leaked_texts and uia_lines:
        for i, line in enumerate(uia_lines):
            for secret_val in leaked_texts:
                if secret_val in line:
                    uia_lines[i] = line.replace(secret_val, "***")


def collect_elements(
    parent_hwnd: int,
    max_depth: int = 5,
    max_nodes: int = 120,
    include_text_labels: bool = False,
    include_uia: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Collect unified, deduplicated elements (Win32 + UIA) with Set-of-Mark refs, plus raw Win32 & UIA dump."""
    vl, vt, vr, vb = get_visual_rect(parent_hwnd)
    win_area = max(1, (vr - vl) * (vb - vt))

    win32_children = list_child_controls(parent_hwnd, visible_only=True)
    win32_by_hwnd = {c["hwnd"]: c for c in win32_children}

    uia_lines: list[str] = []
    merged: list[dict[str, Any]] = []
    seen_hwnds: set[int] = set()

    # 1. Walk UIA tree (skippable via include_uia=False for ultra-fast Win32/Delphi inspection)
    if include_uia:
        try:
            root = auto.ControlFromHandle(parent_hwnd)

            def walk(node: Any, depth: int) -> None:
                if depth > max_depth or len(uia_lines) >= max_nodes:
                    return
                try:
                    children = node.GetChildren()
                except Exception:  # noqa: BLE001
                    return
                for ch in children:
                    if len(uia_lines) >= max_nodes:
                        return
                    try:
                        ct = ch.ControlTypeName or ""
                        nm = (ch.Name or "").strip()
                        cls = ch.ClassName or ""
                        aid = (ch.AutomationId or "").strip()
                        nh = int(ch.NativeWindowHandle or 0)
                        r = ch.BoundingRectangle
                        rect = [int(r.left), int(r.top), int(r.right), int(r.bottom)]
                        aid_part = f" aid={aid!r}" if aid else ""
                        uia_lines.append(
                            f"{'  ' * depth}{ct} cls={cls!r}{aid_part} name={nm[:60]!r} "
                            f"rect=({rect[0]},{rect[1]},{rect[2]},{rect[3]})"
                        )

                        w = rect[2] - rect[0]
                        h = rect[3] - rect[1]
                        if w >= 6 and h >= 6 and not getattr(ch, "IsOffscreen", False):
                            rel = [rect[0] - vl, rect[1] - vt, rect[2] - vl, rect[3] - vt]
                            is_interactive = ct in INTERACTIVE_UIA_TYPES
                            is_label = include_text_labels and ct == "TextControl" and bool(nm)
                            too_big = (w * h) > (win_area * 0.85) and ct not in ("EditControl", "DocumentControl")
                            if (is_interactive or is_label) and not too_big:
                                w32 = win32_by_hwnd.get(nh) if nh else None
                                if nh:
                                    seen_hwnds.add(nh)
                                is_pw = bool(getattr(ch, "IsPassword", False) or (w32 and w32.get("is_password")))
                                val = "***" if is_pw else _safe_uia_value(ch, control_type=ct)
                                text_val = "***" if is_pw else (w32["text"] if (w32 and w32.get("text")) else (val or nm))
                                merged.append(
                                    {
                                        "source": "win32+uia" if w32 else "uia",
                                        "hwnd": nh,
                                        "child_idx": w32["idx"] if w32 else None,
                                        "control_type": ct,
                                        "cls": cls or (w32["cls"] if w32 else ""),
                                        "name": "***" if is_pw else (nm or (w32["text"] if w32 else "")),
                                        "text": text_val,
                                        "automation_id": aid,
                                        "enabled": bool(ch.IsEnabled),
                                        "is_password": is_pw,
                                        "rect": rect,
                                        "rel_rect": rel,
                                        "center_screen": [(rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2],
                                        "center_rel": [(rel[0] + rel[2]) // 2, (rel[1] + rel[3]) // 2],
                                    }
                                )
                    except Exception:  # noqa: BLE001
                        pass
                    walk(ch, depth + 1)

            walk(root, 0)
        except Exception as exc:  # noqa: BLE001
            uia_lines.append(f"UIA error: {exc}")

    # 2. Add Win32 controls not already represented by UIA (critical for Delphi/DevExpress/VCL/legacy Win32)
    for c in win32_children:
        if c["hwnd"] in seen_hwnds:
            continue
        rect = c["rect"]
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        if w < 6 or h < 6:
            continue
        cls_l = c["cls"].lower()
        is_container = any(k in cls_l for k in ("panel", "groupbox", "pagecontrol", "bevel", "frame"))
        is_huge_wrapper = (w * h) > (win_area * 0.72) and not any(k in cls_l for k in ("edit", "memo", "richedit", "grid", "list"))
        if (is_container and (w * h) > (win_area * 0.5)) or is_huge_wrapper:
            continue
        if any(_rect_iou(rect, m["rect"]) > 0.85 for m in merged):
            continue
        rel = [rect[0] - vl, rect[1] - vt, rect[2] - vl, rect[3] - vt]
        merged.append(
            {
                "source": "win32",
                "hwnd": c["hwnd"],
                "child_idx": c["idx"],
                "control_type": _infer_control_type_from_cls(c["cls"]),
                "cls": c["cls"],
                "name": c["text"],
                "text": c["text"],
                "automation_id": "",
                "enabled": c["enabled"],
                "is_password": c.get("is_password", False),
                "rect": rect,
                "rel_rect": rel,
                "center_screen": [(rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2],
                "center_rel": [(rel[0] + rel[2]) // 2, (rel[1] + rel[3]) // 2],
            }
        )

    # 3. Propagate password masking to wrapping containers (e.g. DevExpress TcxTextEdit)
    _propagate_password_masks(merged, win32_children, uia_lines)

    # 4. Sort visually (top-to-bottom bands of 12px, then left-to-right) and assign 1-based refs
    merged.sort(key=lambda e: (e["rel_rect"][1] // 12, e["rel_rect"][0]))
    for idx, el in enumerate(merged, 1):
        el["ref"] = idx

    return merged, win32_children, uia_lines


def _infer_control_type_from_cls(cls: str) -> str:
    cl = cls.lower()
    if "button" in cl or "bitbtn" in cl or "speedbutton" in cl:
        return "ButtonControl"
    if "combo" in cl:
        return "ComboBoxControl"
    if "edit" in cl or "memo" in cl or "richedit" in cl or "maskedit" in cl:
        return "EditControl"
    if "check" in cl:
        return "CheckBoxControl"
    if "radio" in cl:
        return "RadioButtonControl"
    if "tab" in cl:
        return "TabItemControl"
    if "list" in cl or "grid" in cl:
        return "ListControl"
    if "tree" in cl:
        return "TreeControl"
    return "CustomControl"


def resolve_element(
    elements: list[dict[str, Any]],
    ref: int | None = None,
    name: str | None = None,
    automation_id: str | None = None,
    control_type: str | None = None,
    child_hwnd: int | None = None,
    child_idx: int | None = None,
) -> tuple[dict[str, Any], str]:
    """Resolve a target element from collected elements by ref, automation_id, hwnd, child_idx, or name."""
    if ref is not None:
        for el in elements:
            if el.get("ref") == int(ref):
                return el, f"ref:{ref}"
        raise ElementNotFoundError(
            f"Elemento ref={ref} nao encontrado (disponiveis: 1..{len(elements)}).",
            hint="Chame inspect novamente para atualizar os refs [1..N] da tela atual.",
            details={"ref": ref, "available_count": len(elements)},
        )

    if automation_id:
        aid_l = automation_id.strip().lower()
        for el in elements:
            if (el.get("automation_id") or "").lower() == aid_l:
                return el, f"automation_id:{automation_id}"
        raise ElementNotFoundError(
            f"Elemento automation_id={automation_id!r} nao encontrado.",
            details={"automation_id": automation_id},
        )

    if child_hwnd is not None:
        for el in elements:
            if el.get("hwnd") == int(child_hwnd):
                return el, f"child_hwnd:{child_hwnd}"
        # Synthetic element for explicit raw HWND
        r = get_rect(int(child_hwnd))
        return (
            {
                "ref": None,
                "hwnd": int(child_hwnd),
                "cls": get_class_name(int(child_hwnd)),
                "name": "",
                "text": "",
                "control_type": _infer_control_type_from_cls(get_class_name(int(child_hwnd))),
                "rect": list(r),
                "center_screen": [(r[0] + r[2]) // 2, (r[1] + r[3]) // 2],
            },
            f"child_hwnd:{child_hwnd}",
        )

    if child_idx is not None:
        for el in elements:
            if el.get("child_idx") == int(child_idx):
                return el, f"child_idx:{child_idx}"
        raise ElementNotFoundError(f"Elemento child_idx={child_idx} nao encontrado.")

    if name is not None:
        needle = norm_label(name)
        ct_filter = control_type.strip().lower() if control_type else None
        pool = [
            e
            for e in elements
            if not ct_filter or ct_filter in (e.get("control_type") or "").lower()
        ]
        for el in pool:
            if norm_label(el.get("name", "")) == needle or norm_label(el.get("text", "")) == needle:
                return el, f"name_exact:{el.get('name') or el.get('text')!r}"
        for el in pool:
            if needle in norm_label(el.get("name", "")) or needle in norm_label(el.get("text", "")):
                return el, f"name_substr:{el.get('name') or el.get('text')!r}"
        raise ElementNotFoundError(
            f"Controle name={name!r} (type={control_type!r}) nao encontrado. "
            f"Exemplos: {[(e.get('ref'), e.get('control_type'), e.get('name')) for e in pool[:15]]}",
            hint="Chame inspect(ocr_enrich=true) para conferir rotulos ou aumente timeout_s.",
            details={"name": name, "control_type": control_type},
        )

    if control_type:
        ct_filter = control_type.strip().lower()
        for el in elements:
            if ct_filter in (el.get("control_type") or "").lower():
                return el, f"control_type:{el.get('control_type')}"
        raise ElementNotFoundError(f"Nenhum controle com control_type={control_type!r} encontrado.")

    raise InvalidArgumentError("Informe --ref, --name, --automation-id, --control-type, --child-idx, --child-hwnd ou --x/--y.")


def _find_live_uia_node(parent_hwnd: int, el: dict[str, Any], max_nodes: int = 160) -> Any | None:
    """Locate live UIA control corresponding to a grounded element."""
    target_aid = (el.get("automation_id") or "").strip().lower()
    target_name = norm_label(el.get("name", ""))
    target_rect = el.get("rect")
    try:
        root = auto.ControlFromHandle(parent_hwnd)
    except Exception:  # noqa: BLE001
        return None
    visited = 0
    found = None

    def walk(node: Any, depth: int) -> None:
        nonlocal visited, found
        if depth > 7 or visited >= max_nodes or found is not None:
            return
        try:
            for ch in node.GetChildren():
                visited += 1
                if visited >= max_nodes or found is not None:
                    return
                if target_aid and (ch.AutomationId or "").strip().lower() == target_aid:
                    found = ch
                    return
                r = ch.BoundingRectangle
                crect = [int(r.left), int(r.top), int(r.right), int(r.bottom)]
                if target_rect and _rect_iou(crect, target_rect) > 0.9:
                    if not target_name or norm_label(ch.Name or "") == target_name:
                        found = ch
                        return
                walk(ch, depth + 1)
        except Exception:  # noqa: BLE001
            pass

    walk(root, 0)
    return found


def click_grounded_element(
    parent_hwnd: int,
    el: dict[str, Any],
    how: str,
    double: bool = False,
    right: bool = False,
    middle: bool = False,
    input_mode: str = "auto",
    no_steal: bool = False,
) -> dict[str, Any]:
    """Click a resolved element using UIA patterns when appropriate or Win32/SendInput coordinates."""
    sx, sy = el["center_screen"]
    ct = el.get("control_type", "")
    is_pure_uia = el.get("source") == "uia" or not el.get("hwnd")

    # Prefer UIA patterns for modern UIA-only controls, tabs, checkboxes, menuitems (unless right/double click)
    if input_mode in ("auto", "uia") and not right and not double and not middle:
        should_try_uia = (
            input_mode == "uia"
            or is_pure_uia
            or ct in ("TabItemControl", "MenuItemControl", "CheckBoxControl", "RadioButtonControl")
        )
        if should_try_uia:
            node = _find_live_uia_node(parent_hwnd, el)
            if node is not None:
                try:
                    if ct in ("TabItemControl", "RadioButtonControl", "ListItemControl"):
                        pat = node.GetSelectionItemPattern()
                        if pat is not None:
                            pat.Select()
                            return {"method": f"uia_select({how})", "ref": el.get("ref"), "name": el.get("name"), "screen_xy": [sx, sy]}
                    if ct == "CheckBoxControl":
                        pat = node.GetTogglePattern()
                        if pat is not None:
                            pat.Toggle()
                            return {"method": f"uia_toggle({how})", "ref": el.get("ref"), "name": el.get("name"), "screen_xy": [sx, sy]}
                    if ct in ("MenuItemControl", "ComboBoxControl"):
                        try:
                            pat = node.GetExpandCollapsePattern()
                            if pat is not None:
                                pat.Expand()
                                return {"method": f"uia_expand({how})", "ref": el.get("ref"), "name": el.get("name"), "screen_xy": [sx, sy]}
                        except Exception:  # noqa: BLE001
                            pass
                    pat = node.GetInvokePattern()
                    if pat is not None:
                        pat.Invoke()
                        return {"method": f"uia_invoke({how})", "ref": el.get("ref"), "name": el.get("name"), "screen_xy": [sx, sy]}
                except Exception:  # noqa: BLE001
                    pass

    eff_mode = "foreground" if input_mode == "foreground" else "background"
    res = click_at_screen(
        parent_hwnd,
        sx,
        sy,
        double=double,
        right=right,
        middle=middle,
        input_mode=eff_mode,
        no_steal=no_steal,
    )
    res["resolved_by"] = how
    res["ref"] = el.get("ref")
    res["name"] = el.get("name")
    return res


def enrich_elements_with_ocr(
    elements: list[dict[str, Any]],
    ocr_result: dict[str, Any],
    win_visual_rect: tuple[int, int, int, int] | list[int],
    add_unmatched_ocr: bool = False,
) -> list[dict[str, Any]]:
    """Fuse OCR text into unlabeled owner-drawn Win32/UIA controls and optionally add standalone OCR targets."""
    vl, vt = int(win_visual_rect[0]), int(win_visual_rect[1])
    ocr_lines = ocr_result.get("lines") or []
    all_words: list[dict[str, Any]] = []
    for ln in ocr_lines:
        for wd in ln.get("words") or []:
            all_words.append(wd)

    # 1. Label unlabeled elements whose bounding box contains OCR words
    for el in elements:
        if (el.get("name") or "").strip() or (el.get("text") or "").strip() or el.get("is_password"):
            continue
        r = el.get("rel_rect")
        if not r or len(r) != 4:
            continue
        matched_words = [
            wd
            for wd in all_words
            if (r[0] - 4) <= wd["center"][0] <= (r[2] + 4) and (r[1] - 4) <= wd["center"][1] <= (r[3] + 4)
        ]
        if matched_words:
            matched_words.sort(key=lambda w: (w["rect"][1] // 10, w["rect"][0]))
            joined = " ".join(str(w["text"]) for w in matched_words).strip()
            if joined:
                el["name"] = joined
                el["ocr_text"] = joined
                el["name_source"] = "ocr"

    # 2. Optionally add standalone OCR lines not overlapping any existing control (great for pure Canvas/Direct2D apps)
    if add_unmatched_ocr:
        for ln in ocr_lines:
            lr = ln.get("rect")
            ltxt = str(ln.get("text", "")).strip()
            if not lr or len(lr) != 4 or not ltxt:
                continue
            cx, cy = (lr[0] + lr[2]) // 2, (lr[1] + lr[3]) // 2
            covered = any(
                e.get("rel_rect")
                and e["rel_rect"][0] <= cx <= e["rel_rect"][2]
                and e["rel_rect"][1] <= cy <= e["rel_rect"][3]
                for e in elements
            )
            if not covered:
                scr = [vl + lr[0], vt + lr[1], vl + lr[2], vt + lr[3]]
                elements.append(
                    {
                        "source": "ocr",
                        "hwnd": 0,
                        "child_idx": None,
                        "control_type": "OcrTextControl",
                        "cls": "OCR",
                        "name": ltxt,
                        "text": ltxt,
                        "name_source": "ocr",
                        "automation_id": "",
                        "enabled": True,
                        "is_password": False,
                        "rect": scr,
                        "rel_rect": list(lr),
                        "center_screen": [(scr[0] + scr[2]) // 2, (scr[1] + scr[3]) // 2],
                        "center_rel": [cx, cy],
                    }
                )
        elements.sort(key=lambda e: (e["rel_rect"][1] // 12, e["rel_rect"][0]))
        for idx, el in enumerate(elements, 1):
            el["ref"] = idx

    return elements


def click_grounded_self_healing(
    parent_hwnd: int,
    el: dict[str, Any],
    how: str,
    pids: set[int] | None = None,
    double: bool = False,
    right: bool = False,
    middle: bool = False,
    input_mode: str = "auto",
    self_heal: bool = True,
    no_steal: bool = False,
) -> dict[str, Any]:
    """Execute click with before/after visual verification and automatic fallback strategies when no effect is observed."""
    from win_gui_agent.vision import compute_frame_diff_ratio

    before_img = None
    before_hwnds: set[int] = set()
    try:
        _, _, before_img = capture_window_image(parent_hwnd, crop_dwm=True)
        if pids:
            before_hwnds = {w["hwnd"] for w in enum_all_windows(pids=pids)}
    except Exception:  # noqa: BLE001
        pass

    attempts: list[str] = []
    res = click_grounded_element(
        parent_hwnd, el, how, double=double, right=right, middle=middle, input_mode=input_mode, no_steal=no_steal
    )
    attempts.append(str(res.get("method", "primary")))

    def _check_effect() -> tuple[bool, float, bool]:
        if before_img is None:
            return True, 0.0, False
        time.sleep(0.18)
        win_changed = False
        if pids:
            try:
                after_hwnds = {w["hwnd"] for w in enum_all_windows(pids=pids)}
                win_changed = after_hwnds != before_hwnds
            except Exception:  # noqa: BLE001
                pass
        if win_changed:
            return True, 1.0, True
        try:
            _, _, after_img = capture_window_image(parent_hwnd, crop_dwm=True)
            ratio = compute_frame_diff_ratio(before_img, after_img, channel_tolerance=10)
            return ratio > 0.0004, round(ratio, 5), False
        except Exception:  # noqa: BLE001
            return True, 0.0, False

    changed, diff_ratio, win_changed = _check_effect()
    healed = False

    if (
        not changed
        and self_heal
        and not right
        and not double
        and not middle
        and input_mode in ("auto", "background", "uia")
    ):
        primary_was_uia = str(res.get("method", "")).startswith("uia_")
        # Fallback 1: switch between UIA pattern and Win32 PostMessage
        if not primary_was_uia:
            node = _find_live_uia_node(parent_hwnd, el)
            if node is not None:
                for pat_name in ("GetInvokePattern", "GetTogglePattern", "GetSelectionItemPattern"):
                    try:
                        pat = getattr(node, pat_name)()
                        if pat is not None:
                            if pat_name == "GetInvokePattern":
                                pat.Invoke()
                            elif pat_name == "GetTogglePattern":
                                pat.Toggle()
                            else:
                                pat.Select()
                            attempts.append(f"heal:{pat_name}")
                            changed, diff_ratio, win_changed = _check_effect()
                            if changed:
                                healed = True
                                res["method"] = f"self_healed_{pat_name}({how})"
                                break
                    except Exception:  # noqa: BLE001
                        pass
        else:
            sx, sy = el["center_screen"]
            res2 = click_at_screen(parent_hwnd, sx, sy, input_mode="background", no_steal=no_steal)
            attempts.append(f"heal:{res2['method']}")
            changed, diff_ratio, win_changed = _check_effect()
            if changed:
                healed = True
                res = {**res2, "method": f"self_healed_win32_post({how})", "ref": el.get("ref"), "name": el.get("name")}

        # Fallback 2: safe non-blocking BM_CLICK on Win32 Button controls
        if not changed and el.get("hwnd") and (
            "button" in (el.get("cls") or "").lower() or "button" in (el.get("control_type") or "").lower()
        ):
            if bm_click_timeout(int(el["hwnd"]), timeout_ms=500):
                attempts.append("heal:bm_click_timeout")
                changed, diff_ratio, win_changed = _check_effect()
                if changed:
                    healed = True
                    res["method"] = f"self_healed_bm_click({how})"

    res["visual_changed"] = bool(changed)
    res["visual_diff_ratio"] = diff_ratio
    res["windows_changed"] = bool(win_changed)
    res["healed"] = healed
    res["attempts"] = attempts
    return res


def type_into_grounded_element(
    parent_hwnd: int,
    text: str,
    el: dict[str, Any] | None = None,
    how: str = "",
    x: int | None = None,
    y: int | None = None,
    clear: bool = True,
    mode: str = "auto",
    press_enter: bool = False,
    no_steal: bool = False,
    click_first: bool = True,
) -> dict[str, Any]:
    """Type into a grounded element (ref/name/aid/child_idx) or relative (x, y) point."""
    uia_node = None
    if el is not None:
        target_hwnd = int(el.get("hwnd") or 0)
        sx, sy = el["center_screen"]
        if not target_hwnd:
            target_hwnd, _, _, _, _ = resolve_deepest_child_at_window_point(
                parent_hwnd, el["rel_rect"][0] + (el["rel_rect"][2] - el["rel_rect"][0]) // 2,
                el["rel_rect"][1] + (el["rel_rect"][3] - el["rel_rect"][1]) // 2,
            )
        if mode in ("auto", "uia") and el.get("source") in ("uia", "win32+uia"):
            uia_node = _find_live_uia_node(parent_hwnd, el)
        res = type_into(
            target_hwnd,
            text=text,
            clear=clear,
            mode=mode,
            press_enter=press_enter,
            uia_node=uia_node,
            screen_xy=[sx, sy],
            no_steal=no_steal,
            click_first=click_first,
        )
        res["resolved_by"] = how
        res["ref"] = el.get("ref")
        return res

    if x is not None and y is not None:
        ch_hwnd, _, _, sx, sy = resolve_deepest_child_at_window_point(parent_hwnd, int(x), int(y))
        res = type_into(
            ch_hwnd,
            text=text,
            clear=clear,
            mode=mode,
            press_enter=press_enter,
            screen_xy=[sx, sy],
            no_steal=no_steal,
            click_first=click_first,
        )
        res["resolved_by"] = f"point:({x},{y})"
        return res

    # Fallback: type into currently active/parent window directly
    res = type_into(
        parent_hwnd,
        text=text,
        clear=clear,
        mode=mode,
        press_enter=press_enter,
        no_steal=no_steal,
        click_first=click_first,
    )
    res["resolved_by"] = "window"
    return res
