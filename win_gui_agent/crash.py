# -*- coding: utf-8 -*-
"""Generic crash & error-dialog detectors (process exit, WER, modal error dialogs, madExcept)."""
from __future__ import annotations

import pathlib
import time
from typing import Any

import uiautomation as auto

from win_gui_agent.win32_backend import (
    capture_window_png,
    dump_uia_tree,
    enum_all_windows,
    find_pids_by_name,
    list_child_controls,
)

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


def detect_crashes_in_windows(windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Inspect a list of open windows and report detected crash / fatal error dialogs."""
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

    # Check Windows Error Reporting (WerFault.exe)
    wer_pids = find_pids_by_name("WerFault.exe")
    if wer_pids:
        wer_wins = enum_all_windows(pids=set(wer_pids), min_w=40, min_h=30)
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


def inspect_crashes(pids: set[int], out_dir: pathlib.Path) -> dict[str, Any]:
    """Unified crash inspection: returns all detected crashes plus detailed madExcept dump if present."""
    wins = enum_all_windows(pids=pids)
    findings = detect_crashes_in_windows(wins)
    mad = inspect_madexcept(pids, out_dir)
    if mad.get("detected"):
        return {
            "detected": True,
            "count": max(1, len(findings)),
            "findings": findings,
            "madexcept": mad,
        }
    screenshots: list[str] = []
    for idx, f in enumerate(findings, 1):
        shot = out_dir / f"crash_{f['detector']}_{idx}.png"
        try:
            capture_window_png(int(f["hwnd"]), shot)
            f["screenshot"] = str(shot)
            screenshots.append(str(shot))
        except Exception:  # noqa: BLE001
            pass
    return {
        "detected": bool(findings),
        "count": len(findings),
        "findings": findings,
        "screenshots": screenshots,
        "madexcept": mad,
    }
