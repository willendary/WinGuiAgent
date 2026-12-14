# -*- coding: utf-8 -*-
"""Session action recorder and declarative JSON test scenario exporter."""
from __future__ import annotations

import ctypes
import json
import pathlib
import subprocess
import time
from typing import Any

from win_gui_agent.grounding import collect_elements
from win_gui_agent.win32_backend import (
    enum_all_windows,
    get_process_tree_pids,
    get_visual_rect,
    is_pid_alive,
    terminate_process_tree,
)

u32 = ctypes.windll.user32
VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
VK_ESCAPE = 0x1B


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
u32.GetAsyncKeyState.restype = ctypes.c_short
u32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
u32.GetCursorPos.restype = ctypes.c_bool


def export_recorded_scenario(
    name: str,
    recorded_steps: list[dict[str, Any]],
    out_path: str | pathlib.Path | None = None,
    append_no_crash: bool = True,
) -> dict[str, Any]:
    """Convert recorded interactive actions into a clean, runnable declarative JSON scenario."""
    clean_steps: list[dict[str, Any]] = []
    secret_idx = 0
    vars_dict: dict[str, str] = {}

    for idx, raw in enumerate(recorded_steps, 1):
        step = dict(raw)
        action = str(step.get("action", "")).strip().lower()
        if not action or action in ("health", "windows"):
            continue
        if action == "type" and step.get("secret"):
            secret_idx += 1
            var_name = f"SECRET_{secret_idx}"
            step["text"] = f"${{{var_name}}}"
            vars_dict[var_name] = "<DEFINE_VIA_ENV_OR_VAR>"
        step.setdefault("label", f"step_{idx}_{action}")
        clean_steps.append(step)

    if append_no_crash and not any(s.get("action") == "assert" and s.get("kind") == "no_crash" for s in clean_steps):
        clean_steps.append({"label": "Garantir ausencia de crash", "action": "assert", "kind": "no_crash"})

    scenario: dict[str, Any] = {
        "name": name,
        "vars": vars_dict,
        "steps": clean_steps,
    }
    saved_str = None
    if out_path is not None:
        p = pathlib.Path(out_path).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(scenario, ensure_ascii=False, indent=2), encoding="utf-8")
        saved_str = str(p)
    return {"scenario": scenario, "step_count": len(clean_steps), "saved_path": saved_str}


def record_human_session(
    exe_path: str,
    out_path: str | pathlib.Path,
    args: list[str] | None = None,
    duration_s: float = 120.0,
    poll_s: float = 0.05,
    scenario_name: str | None = None,
) -> dict[str, Any]:
    """Launch an executable, watch user mouse clicks inside its windows, and export a JSON scenario."""
    import shutil

    exe_cand = pathlib.Path(exe_path)
    exe_str = str(exe_cand.resolve()) if exe_cand.is_file() else (shutil.which(exe_path) or exe_path)
    proc = subprocess.Popen([exe_str, *(args or [])])
    steps: list[dict[str, Any]] = [
        {"label": f"Iniciar {pathlib.Path(exe_str).name}", "action": "start", "exe_path": exe_str, "args": list(args or []), "wait_s": 2.0}
    ]
    time.sleep(1.0)
    t0 = time.time()
    prev_l = False
    prev_r = False

    try:
        while time.time() - t0 < float(duration_s):
            if not is_pid_alive(proc.pid):
                break
            if u32.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
                # Allow stopping recording with Ctrl+Shift+Esc or simple process close
                pass
            cur_l = bool(u32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
            cur_r = bool(u32.GetAsyncKeyState(VK_RBUTTON) & 0x8000)
            clicked_btn = None
            if cur_l and not prev_l:
                clicked_btn = "left"
            elif cur_r and not prev_r:
                clicked_btn = "right"
            prev_l, prev_r = cur_l, cur_r

            if clicked_btn:
                pt = _POINT()
                if u32.GetCursorPos(ctypes.byref(pt)):
                    pids = get_process_tree_pids(proc.pid)
                    wins = enum_all_windows(pids=pids)
                    for w in wins:
                        vl, vt, vr, vb = get_visual_rect(w["hwnd"])
                        if vl <= pt.x <= vr and vt <= pt.y <= vb:
                            rel_x, rel_y = int(pt.x - vl), int(pt.y - vt)
                            step: dict[str, Any] = {
                                "action": "click",
                                "window_cls": w["cls"],
                                "right": clicked_btn == "right",
                            }
                            try:
                                els, _, _ = collect_elements(w["hwnd"], max_depth=4, max_nodes=100)
                                hits = [
                                    e
                                    for e in els
                                    if e["rel_rect"][0] <= rel_x <= e["rel_rect"][2]
                                    and e["rel_rect"][1] <= rel_y <= e["rel_rect"][3]
                                ]
                                if hits:
                                    hits.sort(
                                        key=lambda e: (e["rel_rect"][2] - e["rel_rect"][0]) * (e["rel_rect"][3] - e["rel_rect"][1])
                                    )
                                    best = hits[0]
                                    if best.get("automation_id"):
                                        step["automation_id"] = best["automation_id"]
                                    elif best.get("name"):
                                        step["name"] = best["name"]
                                    else:
                                        step["x"], step["y"] = rel_x, rel_y
                                else:
                                    step["x"], step["y"] = rel_x, rel_y
                            except Exception:  # noqa: BLE001
                                step["x"], step["y"] = rel_x, rel_y
                            steps.append(step)
                            break
            time.sleep(poll_s)
    finally:
        if is_pid_alive(proc.pid):
            terminate_process_tree(get_process_tree_pids(proc.pid))
        try:
            proc.wait(timeout=3)
        except Exception:  # noqa: BLE001
            pass

    name = scenario_name or pathlib.Path(out_path).stem
    return export_recorded_scenario(name=name, recorded_steps=steps, out_path=out_path)
