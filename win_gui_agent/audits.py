# -*- coding: utf-8 -*-
"""Multi-resolution responsive layout audit and keyboard accessibility (a11y / Tab Order) auditor."""
from __future__ import annotations

import ctypes
import time
from typing import Any, TYPE_CHECKING

import uiautomation as auto

from win_gui_agent.grounding import INTERACTIVE_UIA_TYPES, collect_elements
from win_gui_agent.linter import _is_chrome_control, lint_window_layout
from win_gui_agent.vision import run_windows_ocr
from win_gui_agent.win32_backend import (
    capture_window_image,
    focus_window_control,
    get_class_name,
    get_control_text,
    get_rect,
    manage_window,
    send_key,
    u32,
)

if TYPE_CHECKING:
    from win_gui_agent.daemon import GuiSessionController

u32.GetFocus.argtypes = []
u32.GetFocus.restype = ctypes.c_void_p

DEFAULT_VIEWPORTS: list[Any] = [[800, 600], [1024, 768], [1366, 768]]


def run_responsive_audit(
    controller: "GuiSessionController",
    window_info: dict[str, Any],
    viewports: list[Any] | None = None,
    use_ocr: bool = False,
    restore_original: bool = True,
) -> dict[str, Any]:
    """Resize window across multiple viewports, run Visual Layout Linter at each size, and restore original bounds."""
    hwnd = int(window_info["hwnd"])
    orig_l, orig_t, orig_r, orig_b = get_rect(hwnd)
    orig_w, orig_h = max(120, orig_r - orig_l), max(100, orig_b - orig_t)

    vp_list = viewports if viewports else list(DEFAULT_VIEWPORTS)
    results: list[dict[str, Any]] = []
    total_errors = 0
    total_warnings = 0

    try:
        for vp in vp_list:
            if isinstance(vp, str) and vp.strip().lower() == "maximize":
                label = "maximized"
                manage_window(hwnd, "maximize")
            elif isinstance(vp, (list, tuple)) and len(vp) == 2:
                vw, vh = int(vp[0]), int(vp[1])
                label = f"{vw}x{vh}"
                manage_window(hwnd, "resize", x=orig_l, y=orig_t, w=vw, h=vh)
            else:
                continue

            time.sleep(0.25)
            _, _, img = capture_window_image(hwnd, crop_dwm=True)
            elements, _, _ = collect_elements(hwnd, max_depth=5, max_nodes=140, include_text_labels=True)
            ocr_res = run_windows_ocr(img) if use_ocr else None
            lint_out = controller._next_shot_path(window_info["cls"], f"resp_{label}")
            lres = lint_window_layout(window_info, elements, img, ocr_result=ocr_res, out_path=lint_out)
            total_errors += int(lres["error_count"])
            total_warnings += int(lres["warning_count"])
            results.append(
                {
                    "viewport": label,
                    "actual_size": list(img.size),
                    "passed": lres["passed"],
                    "error_count": lres["error_count"],
                    "warning_count": lres["warning_count"],
                    "info_count": lres["info_count"],
                    "issues": lres["issues"],
                    "lint_png": lres["lint_png"],
                }
            )
    finally:
        if restore_original:
            try:
                manage_window(hwnd, "bounds", x=orig_l, y=orig_t, w=orig_w, h=orig_h)
            except Exception:  # noqa: BLE001
                pass

    return {
        "passed": total_errors == 0,
        "window_cls": window_info.get("cls", ""),
        "viewports_tested": len(results),
        "total_errors": total_errors,
        "total_warnings": total_warnings,
        "results": results,
    }


def _get_focused_descriptor() -> dict[str, Any] | None:
    try:
        fc = auto.GetFocusedControl()
        if fc is not None:
            return {
                "hwnd": int(fc.NativeWindowHandle or 0),
                "cls": fc.ClassName or "",
                "control_type": fc.ControlTypeName or "",
                "name": (fc.Name or "").strip(),
                "automation_id": (fc.AutomationId or "").strip(),
            }
    except Exception:  # noqa: BLE001
        pass
    fh = u32.GetFocus()
    if fh:
        ih = int(fh)
        return {
            "hwnd": ih,
            "cls": get_class_name(ih),
            "control_type": "",
            "name": get_control_text(ih),
            "automation_id": "",
        }
    return None


def run_a11y_audit(
    window_info: dict[str, Any],
    max_tabs: int = 25,
    check_tab_order: bool = True,
) -> dict[str, Any]:
    """Run static accessibility checks (missing names, duplicate AutomationIds) + active keyboard Tab-order audit."""
    hwnd = int(window_info["hwnd"])
    elements, _, _ = collect_elements(hwnd, max_depth=5, max_nodes=160, include_text_labels=False)
    body_els = [e for e in elements if not _is_chrome_control(e)]
    interactive = [e for e in body_els if e.get("control_type") in INTERACTIVE_UIA_TYPES]

    issues: list[dict[str, Any]] = []
    seen_aids: dict[str, int] = {}

    for el in interactive:
        nm = (el.get("name") or "").strip()
        aid = (el.get("automation_id") or "").strip()
        r = el.get("rel_rect") or [0, 0, 0, 0]
        ew, eh = r[2] - r[0], r[3] - r[1]

        if not nm and not aid:
            issues.append(
                {
                    "rule": "missing_accessible_name",
                    "severity": "warning",
                    "ref": el.get("ref"),
                    "control_type": el.get("control_type"),
                    "message": f"Controle interativo ref={el.get('ref')} ({el.get('control_type')}) sem Name e sem AutomationId.",
                }
            )
        if aid:
            aid_l = aid.lower()
            if aid_l in seen_aids:
                issues.append(
                    {
                        "rule": "duplicate_automation_id",
                        "severity": "error",
                        "refs": [seen_aids[aid_l], el.get("ref")],
                        "automation_id": aid,
                        "message": f"AutomationId duplicado {aid!r} nos controles ref={seen_aids[aid_l]} e ref={el.get('ref')}.",
                    }
                )
            else:
                seen_aids[aid_l] = int(el.get("ref") or 0)
        if el.get("enabled", True) and 0 < ew < 16 or 0 < eh < 16:
            issues.append(
                {
                    "rule": "small_touch_target",
                    "severity": "info",
                    "ref": el.get("ref"),
                    "size": [ew, eh],
                    "message": f"Alvo interativo reduzido ({ew}x{eh}px) em ref={el.get('ref')}.",
                }
            )

    tab_sequence: list[dict[str, Any]] = []
    focus_trap = False
    if check_tab_order and interactive:
        focus_window_control(hwnd)
        time.sleep(0.08)
        visited_keys: list[str] = []
        same_streak = 0
        for step_i in range(1, max(1, int(max_tabs)) + 1):
            send_key(hwnd, "TAB", input_mode="background")
            time.sleep(0.06)
            desc = _get_focused_descriptor()
            if not desc:
                continue
            key = f"{desc['hwnd']}:{desc['automation_id']}:{desc['name']}:{desc['cls']}"
            tab_sequence.append({"step": step_i, **desc})
            if visited_keys and visited_keys[-1] == key:
                same_streak += 1
                if same_streak >= 3 and len(interactive) > 1:
                    focus_trap = True
                    issues.append(
                        {
                            "rule": "focus_trap",
                            "severity": "error",
                            "control": desc,
                            "message": f"Armadilha de foco (TAB preso em {desc['cls']}:{desc['name']!r}).",
                        }
                    )
                    break
            else:
                same_streak = 0
            if len(visited_keys) >= 2 and key == visited_keys[0]:
                break
            visited_keys.append(key)

    err_n = sum(1 for i in issues if i["severity"] == "error")
    warn_n = sum(1 for i in issues if i["severity"] == "warning")
    info_n = sum(1 for i in issues if i["severity"] == "info")

    return {
        "passed": err_n == 0,
        "window_cls": window_info.get("cls", ""),
        "interactive_count": len(interactive),
        "unique_tab_stops": len({(t["hwnd"], t["name"], t["cls"]) for t in tab_sequence}),
        "focus_trap_detected": focus_trap,
        "error_count": err_n,
        "warning_count": warn_n,
        "info_count": info_n,
        "issues": issues,
        "tab_sequence": tab_sequence,
    }
