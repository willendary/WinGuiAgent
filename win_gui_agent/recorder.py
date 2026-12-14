# -*- coding: utf-8 -*-
"""Session action recorder v2 (mouse + keyboard + password masking + F9 visual baseline checkpoint) & scenario exporter."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import pathlib
import subprocess
import time
from typing import Any

from win_gui_agent.grounding import collect_elements
from win_gui_agent.win32_backend import (
    capture_window_png,
    enum_all_windows,
    get_process_tree_pids,
    get_visual_rect,
    is_password_control,
    is_pid_alive,
    terminate_process_tree,
)

u32 = ctypes.windll.user32
VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_DELETE = 0x2E
VK_F9 = 0x78


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("flags", wt.DWORD),
        ("hwndActive", wt.HWND),
        ("hwndFocus", wt.HWND),
        ("hwndCapture", wt.HWND),
        ("hwndMenuOwner", wt.HWND),
        ("hwndMoveSize", wt.HWND),
        ("hwndCaret", wt.HWND),
        ("rcCaret", _RECT),
    ]


u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
u32.GetAsyncKeyState.restype = ctypes.c_short
u32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
u32.GetCursorPos.restype = ctypes.c_bool
u32.GetForegroundWindow.argtypes = []
u32.GetForegroundWindow.restype = wt.HWND
u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
u32.GetWindowThreadProcessId.restype = wt.DWORD
u32.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(_GUITHREADINFO)]
u32.GetGUIThreadInfo.restype = wt.BOOL


def get_foreground_focused_hwnd(fg_hwnd: int | None = None) -> int:
    """Resolve the focused child HWND of the active foreground thread cross-process via GetGUIThreadInfo."""
    target = int(fg_hwnd) if fg_hwnd else int(u32.GetForegroundWindow() or 0)
    if not target:
        return 0
    pid_out = wt.DWORD(0)
    tid = int(u32.GetWindowThreadProcessId(target, ctypes.byref(pid_out)) or 0)
    if not tid:
        return 0
    info = _GUITHREADINFO()
    info.cbSize = ctypes.sizeof(_GUITHREADINFO)
    if u32.GetGUIThreadInfo(tid, ctypes.byref(info)):
        return int(info.hwndFocus or 0)
    return 0


def is_focused_password_control(fg_hwnd: int | None = None) -> bool:
    """Detect whether the currently focused control (even via TAB across processes) is a password field."""
    focused = get_foreground_focused_hwnd(fg_hwnd)
    if focused and is_password_control(focused):
        return True
    try:
        import uiautomation as auto

        ctrl = auto.GetFocusedControl()
        if ctrl is not None and bool(getattr(ctrl, "IsPassword", False)):
            return True
    except Exception:  # noqa: BLE001
        pass
    return False

_SPECIAL_VKS: dict[int, str] = {
    VK_RETURN: "ENTER",
    VK_TAB: "TAB",
    VK_ESCAPE: "ESC",
    VK_DELETE: "DELETE",
}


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


def _vk_to_char(vk: int, shift_down: bool) -> str | None:
    if vk == VK_SPACE:
        return " "
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x41 <= vk <= 0x5A:
        return chr(vk) if shift_down else chr(vk).lower()
    return None


def record_human_session(
    exe_path: str,
    out_path: str | pathlib.Path,
    args: list[str] | None = None,
    duration_s: float = 120.0,
    poll_s: float = 0.04,
    scenario_name: str | None = None,
) -> dict[str, Any]:
    """Launch exe, record mouse clicks, keyboard typing (auto-masking passwords), and F9 baseline checkpoints."""
    import shutil

    out_p = pathlib.Path(out_path).resolve()
    baselines_dir = out_p.parent / f"{out_p.stem}_baselines"

    exe_cand = pathlib.Path(exe_path)
    exe_str = str(exe_cand.resolve()) if exe_cand.is_file() else (shutil.which(exe_path) or exe_path)
    proc = subprocess.Popen([exe_str, *(args or [])])
    steps: list[dict[str, Any]] = [
        {"label": f"Iniciar {pathlib.Path(exe_str).name}", "action": "start", "exe_path": exe_str, "args": list(args or []), "wait_s": 2.0}
    ]
    time.sleep(1.0)
    t0 = time.time()

    watched_vks = [VK_LBUTTON, VK_RBUTTON, VK_BACK, VK_TAB, VK_RETURN, VK_ESCAPE, VK_SPACE, VK_DELETE, VK_F9]
    watched_vks.extend(range(0x30, 0x3A))  # 0-9
    watched_vks.extend(range(0x41, 0x5B))  # A-Z
    prev_down: dict[int, bool] = {vk: False for vk in watched_vks}

    typed_buf: list[str] = []
    typed_is_secret = False
    typed_win_cls = ""
    checkpoint_seq = 0

    def _flush_typed() -> None:
        nonlocal typed_buf, typed_is_secret, typed_win_cls
        if not typed_buf:
            return
        steps.append(
            {
                "action": "type",
                "window_cls": typed_win_cls,
                "text": "***" if typed_is_secret else "".join(typed_buf),
                "secret": typed_is_secret,
                "clear": False,
                "mode": "char",
            }
        )
        typed_buf = []
        typed_is_secret = False

    try:
        while time.time() - t0 < float(duration_s):
            if not is_pid_alive(proc.pid):
                break
            pids = get_process_tree_pids(proc.pid)
            fg_hwnd = int(u32.GetForegroundWindow() or 0)
            fg_pid = wt.DWORD(0)
            if fg_hwnd:
                u32.GetWindowThreadProcessId(fg_hwnd, ctypes.byref(fg_pid))
            fg_belongs = int(fg_pid.value) in pids

            shift_down = bool(u32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
            ctrl_down = bool(u32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
            alt_down = bool(u32.GetAsyncKeyState(VK_MENU) & 0x8000)

            for vk in watched_vks:
                down = bool(u32.GetAsyncKeyState(vk) & 0x8000)
                just_pressed = down and not prev_down[vk]
                prev_down[vk] = down
                if not just_pressed:
                    continue

                # Mouse click recording
                if vk in (VK_LBUTTON, VK_RBUTTON):
                    pt = _POINT()
                    if u32.GetCursorPos(ctypes.byref(pt)):
                        wins = enum_all_windows(pids=pids)
                        for w in wins:
                            vl, vt, vr, vb = get_visual_rect(w["hwnd"])
                            if vl <= pt.x <= vr and vt <= pt.y <= vb:
                                _flush_typed()
                                rel_x, rel_y = int(pt.x - vl), int(pt.y - vt)
                                step: dict[str, Any] = {
                                    "action": "click",
                                    "window_cls": w["cls"],
                                    "right": vk == VK_RBUTTON,
                                }
                                typed_win_cls = w["cls"]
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
                                        if best.get("is_password"):
                                            typed_is_secret = True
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
                    continue

                if not fg_belongs:
                    continue

                # F9 visual baseline checkpoint hotkey
                if vk == VK_F9:
                    _flush_typed()
                    wins = enum_all_windows(pids=pids)
                    if wins:
                        checkpoint_seq += 1
                        baselines_dir.mkdir(parents=True, exist_ok=True)
                        b_file = baselines_dir / f"checkpoint_{checkpoint_seq:02d}.png"
                        capture_window_png(wins[0]["hwnd"], b_file, crop_dwm=True)
                        steps.append(
                            {
                                "label": f"Checkpoint visual {checkpoint_seq}",
                                "action": "assert",
                                "kind": "visual_match",
                                "window_cls": wins[0]["cls"],
                                "baseline": str(b_file),
                                "max_diff_ratio": 0.01,
                                "max_shift_px": 1,
                                "min_ssim": 0.98,
                            }
                        )
                    continue

                # Keyboard chords (CTRL+ / ALT+)
                if ctrl_down or alt_down:
                    _flush_typed()
                    mods = []
                    if ctrl_down:
                        mods.append("CTRL")
                    if alt_down:
                        mods.append("ALT")
                    if shift_down:
                        mods.append("SHIFT")
                    kname = _SPECIAL_VKS.get(vk) or (_vk_to_char(vk, True) or "").upper()
                    if kname and kname != " ":
                        steps.append({"action": "key", "window_cls": typed_win_cls, "key": "+".join([*mods, kname])})
                    continue

                if vk == VK_BACK:
                    if typed_buf:
                        typed_buf.pop()
                    else:
                        steps.append({"action": "key", "window_cls": typed_win_cls, "key": "BACK"})
                    continue

                if vk in _SPECIAL_VKS:
                    _flush_typed()
                    steps.append({"action": "key", "window_cls": typed_win_cls, "key": _SPECIAL_VKS[vk]})
                    continue

                ch = _vk_to_char(vk, shift_down)
                if ch is not None:
                    if is_focused_password_control(fg_hwnd):
                        typed_is_secret = True
                    typed_buf.append(ch)
            time.sleep(poll_s)
    finally:
        _flush_typed()
        if is_pid_alive(proc.pid):
            terminate_process_tree(get_process_tree_pids(proc.pid))
        try:
            proc.wait(timeout=3)
        except Exception:  # noqa: BLE001
            pass

    name = scenario_name or out_p.stem
    return export_recorded_scenario(name=name, recorded_steps=steps, out_path=out_p)
