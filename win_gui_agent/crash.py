# -*- coding: utf-8 -*-
"""Generic crash, hang & NTSTATUS diagnostics (PID-scoped WerFault, hung windows, Event Log, madExcept, pluggable detectors)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import datetime
import pathlib
import re
import subprocess
import time
from typing import Any, Callable

import uiautomation as auto

from win_gui_agent.logging_config import get_logger
from win_gui_agent.win32_backend import (
    capture_window_png,
    dump_uia_tree,
    enum_all_windows,
    find_pids_by_name,
    list_child_controls,
)

_log = get_logger("crash")
_u32 = ctypes.WinDLL("user32", use_last_error=True)

WM_NULL = 0x0000
SMTO_ABORTIFHUNG = 0x0002
SMTO_BLOCK = 0x0001
ERROR_TIMEOUT = 1460

_u32.IsHungAppWindow.argtypes = [wt.HWND]
_u32.IsHungAppWindow.restype = wt.BOOL
_u32.SendMessageTimeoutW.argtypes = [
    wt.HWND,
    wt.UINT,
    wt.WPARAM,
    wt.LPARAM,
    wt.UINT,
    wt.UINT,
    ctypes.POINTER(ctypes.c_size_t),
]
_u32.SendMessageTimeoutW.restype = ctypes.c_ssize_t

CRASH_KEYWORDS = (
    "unhandled exception",
    "excecao nao tratada",
    "exceção não tratada",
    "access violation",
    "fatal error",
    "erro fatal",
    "erro critico",
    "erro crítico",
    "parou de funcionar",
    "has stopped working",
    "application error",
    "runtime error",
    "stack overflow",
    "segfault",
    "assertion failed",
)

NTSTATUS_TABLE: dict[int, tuple[str, str]] = {
    0x00000000: ("EXIT_OK", "Encerramento normal (codigo 0)."),
    0xC0000005: ("STATUS_ACCESS_VIOLATION", "Violacao de acesso a memoria (Access Violation)."),
    0xC00000FD: ("STATUS_STACK_OVERFLOW", "Estouro de pilha (Stack Overflow)."),
    0xC0000094: ("STATUS_INTEGER_DIVIDE_BY_ZERO", "Divisao inteira por zero."),
    0xC000001D: ("STATUS_ILLEGAL_INSTRUCTION", "Instrucao de CPU ilegal."),
    0xC0000409: ("STATUS_STACK_BUFFER_OVERRUN", "Corrupcao de buffer de pilha (Fast Fail / GS cookie)."),
    0xC0000374: ("STATUS_HEAP_CORRUPTION", "Corrupcao de heap nativa."),
    0xC0000135: ("STATUS_DLL_NOT_FOUND", "DLL obrigatoria nao encontrada."),
    0xC000013A: ("STATUS_CONTROL_C_EXIT", "Processo interrompido por CTRL+C / sinal."),
    0xC0000142: ("STATUS_DLL_INIT_FAILED", "Falha na inicializacao de DLL."),
    0x80000003: ("STATUS_BREAKPOINT", "Breakpoint / falha fatal de depuracao."),
    0xE0434352: ("CLR_MANAGED_EXCEPTION", "Excecao .NET / CLR nao tratada."),
    0x0EEDFADE: ("DELPHI_EXTERNAL_EXCEPTION", "Excecao Delphi/VCL nao tratada."),
}

CrashDetectorFn = Callable[[list[dict[str, Any]], set[int] | None], list[dict[str, Any]]]
_CUSTOM_DETECTORS: dict[str, CrashDetectorFn] = {}


def register_crash_detector(name: str, fn: CrashDetectorFn) -> None:
    """Register an extensible crash detector plugin function."""
    _CUSTOM_DETECTORS[name.strip()] = fn


def unregister_crash_detector(name: str) -> None:
    _CUSTOM_DETECTORS.pop(name.strip(), None)


def decode_exit_code(returncode: int | None) -> dict[str, Any]:
    """Decode signed/unsigned Windows process exit code into structured NTSTATUS info."""
    if returncode is None:
        return {"returncode": None, "unsigned": None, "hex": None, "name": "UNKNOWN", "description": "Codigo de saida indisponivel.", "is_crash": False}
    uval = int(returncode) & 0xFFFFFFFF
    name, desc = NTSTATUS_TABLE.get(uval, ("EXIT_NONZERO" if uval else "EXIT_OK", f"Encerramento com codigo 0x{uval:08X}."))
    is_crash = bool(uval >= 0x80000000 or uval in (0x0EEDFADE, 0xE0434352))
    return {
        "returncode": int(returncode),
        "unsigned": uval,
        "hex": f"0x{uval:08X}",
        "name": name,
        "description": desc,
        "is_crash": is_crash,
    }


def _get_werfault_target_pid(wer_pid: int) -> int | None:
    """Resolve the crashing target PID referenced by WerFault.exe (`-p <pid>` command line)."""
    try:
        ps_cmd = (
            f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(wer_pid)}' -ErrorAction SilentlyContinue).CommandLine"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.0,
        )
        cmdline = (proc.stdout or "").strip()
        m = re.search(r"(?:^|\s)[-/]p\s+(\d+)", cmdline, re.IGNORECASE)
        if m:
            return int(m.group(1))
    except Exception as exc:  # noqa: BLE001
        _log.debug("werfault_pid_lookup_failed", extra={"data": {"wer_pid": wer_pid, "error": str(exc)}})
    return None


def detect_hung_windows(windows: list[dict[str, Any]], timeout_ms: int = 1000) -> list[dict[str, Any]]:
    """Detect frozen / non-responsive windows via IsHungAppWindow and SendMessageTimeoutW(WM_NULL)."""
    hung: list[dict[str, Any]] = []
    for w in windows:
        hwnd = int(w["hwnd"])
        is_hung_api = bool(_u32.IsHungAppWindow(hwnd))
        timed_out = False
        if not is_hung_api:
            res = ctypes.c_size_t(0)
            ok = _u32.SendMessageTimeoutW(
                hwnd,
                WM_NULL,
                0,
                0,
                SMTO_ABORTIFHUNG | SMTO_BLOCK,
                max(100, int(timeout_ms)),
                ctypes.byref(res),
            )
            if not ok:
                err = ctypes.get_last_error()
                if err in (0, ERROR_TIMEOUT):
                    timed_out = True
        if is_hung_api or timed_out:
            hung.append(
                {
                    "detector": "hung_window",
                    "severity": "error",
                    "hwnd": hwnd,
                    "cls": w.get("cls", ""),
                    "title": w.get("title", ""),
                    "reason": "IsHungAppWindow" if is_hung_api else f"SendMessageTimeoutW(WM_NULL) > {timeout_ms}ms",
                }
            )
    return hung


def query_windows_crash_events(
    exe_name: str | None = None,
    since_ts: float | None = None,
    max_events: int = 5,
) -> list[dict[str, Any]]:
    """Query Windows Application Event Log (Event ID 1000/1001) scoped to session start time & optional exe name."""
    since_dt = datetime.datetime.fromtimestamp(
        since_ts if since_ts is not None else (time.time() - 300.0),
        tz=datetime.timezone.utc,
    ).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    xpath = f"*[System[(EventID=1000 or EventID=1001) and TimeCreated[@SystemTime>='{since_dt}']]]"
    try:
        proc = subprocess.run(
            ["wevtutil", "qe", "Application", f"/q:{xpath}", f"/c:{max(1, int(max_events))}", "/f:text"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.5,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        blocks = [b.strip() for b in re.split(r"(?=Event\[\d+\]:)", proc.stdout) if b.strip()]
        out: list[dict[str, Any]] = []
        exe_l = pathlib.Path(exe_name).name.lower() if exe_name else ""
        for blk in blocks:
            if exe_l and exe_l not in blk.lower():
                continue
            out.append({"source": "windows_event_log", "preview": blk[:600]})
        return out
    except Exception as exc:  # noqa: BLE001
        _log.debug("event_log_query_skipped", extra={"data": {"error": str(exc)}})
        return []


def detect_crashes_in_windows(
    windows: list[dict[str, Any]],
    *,
    target_pids: set[int] | None = None,
    check_hang: bool = False,
    hang_timeout_ms: int = 1000,
) -> list[dict[str, Any]]:
    """Inspect open windows and report crash dialogs, PID-scoped WerFault.exe, optional hangs, and custom plugins."""
    findings: list[dict[str, Any]] = []
    for w in windows:
        cls = w.get("cls", "")
        title = w.get("title", "")
        if cls == "madExceptWndClass":
            findings.append(
                {
                    "detector": "madexcept",
                    "severity": "fatal",
                    "hwnd": w["hwnd"],
                    "cls": cls,
                    "title": title,
                }
            )
            continue

        # Check generic modal error dialogs (#32770 or WinForms/WPF exception dialog)
        if cls == "#32770" or "exception" in title.lower() or "fatal" in title.lower():
            texts = [title]
            try:
                for ch in list_child_controls(w["hwnd"], visible_only=True):
                    if ch.get("text"):
                        texts.append(ch["text"])
            except Exception:  # noqa: BLE001
                pass
            combined = " ".join(texts).lower()
            matched_kw = [kw for kw in CRASH_KEYWORDS if kw in combined]
            if matched_kw:
                findings.append(
                    {
                        "detector": "error_dialog",
                        "severity": "error",
                        "hwnd": w["hwnd"],
                        "cls": cls,
                        "title": title,
                        "keywords": matched_kw,
                        "message_preview": " | ".join(t.strip() for t in texts if t.strip())[:400],
                    }
                )

    # Check Windows Error Reporting (WerFault.exe) scoped strictly to target_pids when known
    inferred_pids = set(target_pids) if target_pids is not None else {
        int(w["pid"]) for w in windows if w.get("pid") is not None
    }
    wer_pids = find_pids_by_name("WerFault.exe")
    if wer_pids:
        scoped_wer: set[int] = set()
        for wp in wer_pids:
            if inferred_pids:
                crashing_pid = _get_werfault_target_pid(wp)
                if crashing_pid is not None and crashing_pid in inferred_pids:
                    scoped_wer.add(wp)
            else:
                scoped_wer.add(wp)
        if scoped_wer:
            wer_wins = enum_all_windows(pids=scoped_wer, min_w=40, min_h=30)
            for ww in wer_wins:
                findings.append(
                    {
                        "detector": "wer",
                        "severity": "fatal",
                        "hwnd": ww["hwnd"],
                        "cls": ww["cls"],
                        "title": ww["title"],
                    }
                )

    if check_hang and windows:
        findings.extend(detect_hung_windows(windows, timeout_ms=hang_timeout_ms))

    for det_name, det_fn in list(_CUSTOM_DETECTORS.items()):
        try:
            extra = det_fn(windows, target_pids)
            if extra:
                findings.extend(extra)
        except Exception as exc:  # noqa: BLE001
            _log.warning("custom_crash_detector_failed", extra={"data": {"detector": det_name, "error": str(exc)}})

    return findings


def inspect_madexcept(pids: set[int], out_dir: pathlib.Path) -> dict[str, Any]:
    """If a madExceptWndClass dialog exists for pids, switch to call stacks tab, capture PNG & extract frames."""
    wins = [w for w in enum_all_windows(pids=pids) if w["cls"] == "madExceptWndClass"]
    if not wins:
        return {"detected": False}

    mw = auto.ControlFromHandle(wins[0]["hwnd"])
    tc = mw.TabControl(ClassName="SysTabControl32")
    if not tc.Exists(0.4):
        sb = mw.ButtonControl(Name="show bug report")
        if sb.Exists(0.8):
            try:
                sb.GetInvokePattern().Invoke()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.7)
            wins = [w for w in enum_all_windows(pids=pids) if w["cls"] == "madExceptWndClass"]
            if wins:
                mw = auto.ControlFromHandle(wins[0]["hwnd"])

    main_shot = out_dir / "madexcept_general.png"
    capture_window_png(mw.NativeWindowHandle, main_shot)

    cs_shot = None
    cs_lines: list[str] = []
    cs_tab = mw.TabItemControl(Name="call stacks")
    if cs_tab.Exists(0.8):
        try:
            cs_tab.GetSelectionItemPattern().Select()
            time.sleep(0.35)
        except Exception:  # noqa: BLE001
            pass
        cs_shot = out_dir / "madexcept_callstack.png"
        capture_window_png(mw.NativeWindowHandle, cs_shot)
        for ln in dump_uia_tree(mw.NativeWindowHandle, max_depth=4, max_nodes=45):
            if "ListItem" in ln or "TextControl" in ln:
                cs_lines.append(ln)

    return {
        "detected": True,
        "detector": "madexcept",
        "hwnd": int(mw.NativeWindowHandle),
        "title": wins[0]["title"],
        "general_png": str(main_shot),
        "callstack_png": str(cs_shot) if cs_shot else None,
        "callstack_lines": cs_lines,
    }


def inspect_crashes(
    pids: set[int],
    out_dir: pathlib.Path,
    *,
    check_hang: bool = True,
    hang_timeout_ms: int = 1000,
    include_event_log: bool = False,
    exe_name: str | None = None,
    since_ts: float | None = None,
) -> dict[str, Any]:
    """Unified crash & hang inspection: PID-scoped WerFault, hangs, madExcept, custom detectors & optional Event Log."""
    wins = enum_all_windows(pids=pids)
    findings = detect_crashes_in_windows(
        wins,
        target_pids=pids,
        check_hang=check_hang,
        hang_timeout_ms=hang_timeout_ms,
    )
    mad = inspect_madexcept(pids, out_dir)
    event_log = query_windows_crash_events(exe_name=exe_name, since_ts=since_ts) if include_event_log else []
    if mad.get("detected"):
        return {
            "detected": True,
            "count": max(1, len(findings)),
            "findings": findings,
            "madexcept": mad,
            "event_log": event_log,
        }
    screenshots: list[str] = []
    for idx, f in enumerate(findings, 1):
        shot = out_dir / f"crash_{f['detector']}_{idx}.png"
        try:
            if f.get("hwnd") and f.get("detector") != "hung_window":
                capture_window_png(int(f["hwnd"]), shot)
                f["screenshot"] = str(shot)
                screenshots.append(str(shot))
        except Exception:  # noqa: BLE001
            pass
    return {
        "detected": bool(findings),
        "hang_detected": any(f.get("detector") == "hung_window" for f in findings),
        "count": len(findings),
        "findings": findings,
        "screenshots": screenshots,
        "madexcept": mad,
        "event_log": event_log,
    }
