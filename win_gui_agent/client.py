# -*- coding: utf-8 -*-
"""CLI client for WinGuiAgent (HTTP daemon client, JSON scenario runner, human recorder, and stdio MCP server)."""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from typing import Any

from win_gui_agent import __version__
from win_gui_agent.daemon import serve
from win_gui_agent.recorder import record_human_session
from win_gui_agent.runner import run_scenario


def _post(port: int, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    url = f"http://127.0.0.1:{port}{path}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=210) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} em {path}: {body}") from exc


def _get(port: int, path: str) -> dict[str, Any]:
    url = f"http://127.0.0.1:{port}{path}"
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _parse_kv_list(items: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"Formato esperado CHAVE=VALOR, recebido: {item!r}")
        k, v = item.split("=", 1)
        out[k.strip()] = v
    return out


def _parse_ignore_rects(items: list[str] | None) -> list[list[int]]:
    rects: list[list[int]] = []
    for item in items or []:
        parts = [int(p.strip()) for p in item.split(",")]
        if len(parts) != 4:
            raise ValueError(f"Formato esperado x1,y1,x2,y2 para --ignore-rect, recebido: {item!r}")
        rects.append(parts)
    return rects


def _add_window_selectors(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--hwnd", type=int)
    sp.add_argument("--cls")
    sp.add_argument("--title")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="win-gui-agent",
        description="Generic AI-first visual testing, Set-of-Mark grounding, OCR, visual diff & GUI automation driver for Windows.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("serve", help="Start HTTP daemon + Live Monitor web UI.")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--out-dir", required=True)

    sp = sub.add_parser("mcp", help="Start stdio MCP (Model Context Protocol) server for AI agents.")
    sp.add_argument("--out-dir", default=None)

    sp = sub.add_parser("health", help="Check daemon health and active session.")
    sp.add_argument("--port", type=int, default=18765)

    sp = sub.add_parser("windows", help="List visible windows (session or all desktop windows).")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--all", action="store_true", help="List all visible windows across desktop.")
    sp.add_argument("--include-minimized", action="store_true")

    sp = sub.add_parser("start", help="Launch ANY Windows executable (optional sandbox or isolated Win32 desktop).")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--exe", help="Path or command name of executable (e.g. notepad.exe, D:\\app\\MyApp.exe).")
    sp.add_argument("--profile", help="Optional JSON profile path.")
    sp.add_argument("--sandbox", choices=["none", "tempdir", "firebird_sky"], help="Optional sandbox provider.")
    sp.add_argument("--input-mode", choices=["auto", "background", "uia", "foreground"], default="auto")
    sp.add_argument("--isolated-desktop", action="store_true", help="Run inside a dedicated Win32 desktop (CreateDesktopW).")
    sp.add_argument("--cwd", help="Working directory override.")
    sp.add_argument("--env", action="append", default=[], help="Extra env var KEY=VALUE (repeatable).")
    sp.add_argument("--arg", action="append", default=[], help="Extra CLI argument for target exe (repeatable).")
    sp.add_argument("--seed-file", action="append", default=[], help="Seed file to copy into tempdir sandbox.")
    sp.add_argument("--isolate-appdata", action="store_true", help="Redirect APPDATA/LOCALAPPDATA to tempdir sandbox.")
    sp.add_argument("--fdb", help="(Optional) Source Firebird .fdb -> auto-enables firebird_sky sandbox.")
    sp.add_argument("--fb-port", type=int)
    sp.add_argument("--reg-base-key")
    sp.add_argument("--xml-name")
    sp.add_argument("--wait", type=float, default=2.0)
    sp.add_argument("--no-capture", action="store_true")
    sp.add_argument("--no-annotate", action="store_true")
    sp.add_argument("--grid", action="store_true")
    sp.add_argument("--ocr-enrich", action="store_true", help="Fuse WinRT OCR labels into unlabeled controls.")
    sp.add_argument("--prefer-gpu", action="store_true", help="Prefer GPU/mss/WGC capture backend.")

    sp = sub.add_parser("attach", help="Attach to an already-running app (does not kill it on stop).")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--pid", type=int)
    sp.add_argument("--process", dest="process_name", help="Process executable name (e.g. notepad.exe).")
    sp.add_argument("--cls")
    sp.add_argument("--title")
    sp.add_argument("--input-mode", choices=["auto", "background", "uia", "foreground"], default="auto")
    sp.add_argument("--no-capture", action="store_true")
    sp.add_argument("--no-annotate", action="store_true")
    sp.add_argument("--grid", action="store_true")

    sp = sub.add_parser("inspect", help="Inspect windows, unified SoM elements (with optional OCR fusion & delta), and screenshots.")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--cls")
    sp.add_argument("--title")
    sp.add_argument("--max-depth", type=int, default=5)
    sp.add_argument("--max-nodes", type=int, default=120)
    sp.add_argument("--no-capture", action="store_true")
    sp.add_argument("--no-annotate", action="store_true")
    sp.add_argument("--grid", action="store_true", help="Draw pixel coordinate grid overlay.")
    sp.add_argument("--grid-step", type=int, default=100)
    sp.add_argument("--ocr-enrich", action="store_true", help="Label unlabeled owner-drawn controls via Windows WinRT OCR.")
    sp.add_argument("--add-ocr-targets", action="store_true", help="Include standalone OCR text lines as clickable refs.")
    sp.add_argument("--delta", action="store_true", help="Include added/removed/changed controls since previous inspect.")
    sp.add_argument("--compact", action="store_true", help="Omit raw win32_children/uia_tree for token savings.")
    sp.add_argument("--screen-fallback", action="store_true")
    sp.add_argument("--prefer-gpu", action="store_true")

    sp = sub.add_parser("screenshot", help="Capture PNG (plus optional SoM / grid / GPU backend) of a window.")
    _add_window_selectors(sp)
    sp.add_argument("--filename")
    sp.add_argument("--annotate", action="store_true")
    sp.add_argument("--grid", action="store_true")
    sp.add_argument("--grid-step", type=int, default=100)
    sp.add_argument("--no-crop-dwm", action="store_true")
    sp.add_argument("--screen-fallback", action="store_true")
    sp.add_argument("--prefer-gpu", action="store_true")

    sp = sub.add_parser("crop", help="Zoom/crop a sub-region or around an element ref (magnifying glass).")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--x1", type=int)
    sp.add_argument("--y1", type=int)
    sp.add_argument("--x2", type=int)
    sp.add_argument("--y2", type=int)
    sp.add_argument("--pad", type=int, default=12)
    sp.add_argument("--zoom", type=float, default=1.5)
    sp.add_argument("--ocr", action="store_true", help="Also run Windows OCR on the cropped region.")
    sp.add_argument("--lang", default="auto")

    sp = sub.add_parser("lint", help="Run automated Visual Layout Linter (overlap, clipping, truncation, contrast, alignment).")
    _add_window_selectors(sp)
    sp.add_argument("--ocr", action="store_true", help="Enable OCR text truncation comparison.")
    sp.add_argument("--no-contrast", action="store_true")
    sp.add_argument("--no-alignment", action="store_true")

    sp = sub.add_parser("click", help="Self-healing click by SoM --ref, --name, --automation-id, --ocr-text, --image, or --x/--y.")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--automation-id")
    sp.add_argument("--control-type")
    sp.add_argument("--child-hwnd", type=int)
    sp.add_argument("--child-idx", type=int)
    sp.add_argument("--x", type=int)
    sp.add_argument("--y", type=int)
    sp.add_argument("--ocr-text", help="Locate text via native Windows OCR and click its center.")
    sp.add_argument("--image", help="Locate template image via FFT matching and click its center.")
    sp.add_argument("--threshold", type=float, default=0.85)
    sp.add_argument("--lang", default="auto")
    sp.add_argument("--double", action="store_true")
    sp.add_argument("--right", action="store_true")
    sp.add_argument("--middle", action="store_true")
    sp.add_argument("--input-mode", choices=["auto", "background", "uia", "foreground"])
    sp.add_argument("--no-self-heal", action="store_true")
    sp.add_argument("--wait", type=float, default=0.6)
    sp.add_argument("--no-capture", action="store_true")
    sp.add_argument("--no-annotate", action="store_true")

    sp = sub.add_parser("hover", help="Hover mouse over element or relative (x, y).")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--automation-id")
    sp.add_argument("--x", type=int)
    sp.add_argument("--y", type=int)
    sp.add_argument("--input-mode", choices=["auto", "background", "uia", "foreground"])
    sp.add_argument("--wait", type=float, default=0.3)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("drag", help="Drag between two coordinates or element refs.")
    _add_window_selectors(sp)
    sp.add_argument("--from-ref", type=int)
    sp.add_argument("--to-ref", type=int)
    sp.add_argument("--x1", type=int)
    sp.add_argument("--y1", type=int)
    sp.add_argument("--x2", type=int)
    sp.add_argument("--y2", type=int)
    sp.add_argument("--steps", type=int, default=12)
    sp.add_argument("--duration", type=float, default=0.25)
    sp.add_argument("--right", action="store_true")
    sp.add_argument("--input-mode", choices=["auto", "background", "uia", "foreground"])
    sp.add_argument("--wait", type=float, default=0.5)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("scroll", help="Scroll mouse wheel vertically or horizontally.")
    _add_window_selectors(sp)
    sp.add_argument("--delta", type=int, default=-3)
    sp.add_argument("--horizontal", action="store_true")
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--x", type=int)
    sp.add_argument("--y", type=int)
    sp.add_argument("--input-mode", choices=["auto", "background", "uia", "foreground"])
    sp.add_argument("--wait", type=float, default=0.4)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("type", help="Type text into a control or window.")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--automation-id")
    sp.add_argument("--control-type")
    sp.add_argument("--child-hwnd", type=int)
    sp.add_argument("--child-idx", type=int)
    sp.add_argument("--x", type=int)
    sp.add_argument("--y", type=int)
    sp.add_argument("--text", required=True)
    sp.add_argument("--secret", action="store_true")
    sp.add_argument("--no-clear", action="store_true")
    sp.add_argument("--mode", choices=["auto", "char", "settext", "uia", "sendinput"], default="auto")
    sp.add_argument("--enter", action="store_true")
    sp.add_argument("--wait", type=float, default=0.4)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("key", help="Send a virtual key or modifier chord (e.g. ENTER, CTRL+S, ALT+F4, SHIFT+TAB).")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--child-hwnd", type=int)
    sp.add_argument("--key", required=True)
    sp.add_argument("--input-mode", choices=["auto", "background", "uia", "foreground"])
    sp.add_argument("--wait", type=float, default=0.5)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("menu", help="List or invoke MainMenu, #32768 popup, or UIA MenuBar items.")
    _add_window_selectors(sp)
    sp.add_argument("--list", action="store_true")
    sp.add_argument("--invoke")
    sp.add_argument("--wait", type=float, default=0.8)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("window", help="Manage window state/geometry (resize, move, maximize, minimize, restore, focus, close).")
    _add_window_selectors(sp)
    sp.add_argument("--action", required=True, choices=["move", "resize", "bounds", "maximize", "minimize", "restore", "focus", "close"])
    sp.add_argument("--x", type=int)
    sp.add_argument("--y", type=int)
    sp.add_argument("--w", type=int)
    sp.add_argument("--h", type=int)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("select", help="Select an option in a ComboBox or ListBox.")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--automation-id")
    sp.add_argument("--control-type")
    sp.add_argument("--option", required=True)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("checkbox", help="Idempotently check or uncheck a CheckBox control.")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--automation-id")
    sp.add_argument("--unchecked", action="store_true", help="Uncheck instead of check.")
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("table", help="Read structured headers & rows from a DataGrid/ListView (with OCR fallback).")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--automation-id")
    sp.add_argument("--no-ocr-fallback", action="store_true")
    sp.add_argument("--max-rows", type=int, default=100)

    sp = sub.add_parser("file-dialog", help="Fill and confirm a standard Windows #32770 Open/Save dialog.")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--path", required=True)
    sp.add_argument("--confirm", help="Optional button caption override (default Abrir/Salvar/Open/Save).")

    sp = sub.add_parser("clipboard", help="Read or write Windows clipboard text.")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--set", dest="set_text", help="Text to copy into clipboard (omit to read).")

    sp = sub.add_parser("ocr", help="Run persistent native Windows WinRT OCR on a window or image file.")
    _add_window_selectors(sp)
    sp.add_argument("--image", help="Optional path to an image file instead of capturing active window.")
    sp.add_argument("--query", help="Optional text to locate and return bounding boxes for.")
    sp.add_argument("--lang", default="auto")

    sp = sub.add_parser("find-image", help="Locate a template image via exact FFT template matching (multi-scale & alpha mask).")
    _add_window_selectors(sp)
    sp.add_argument("--template", required=True)
    sp.add_argument("--threshold", type=float, default=0.85)
    sp.add_argument("--max-matches", type=int, default=5)
    sp.add_argument("--multi-scale", action="store_true", help="Test scales 0.75x..1.5x for DPI invariance.")

    sp = sub.add_parser("diff", help="Perceptual & pixel visual diff (SSIM, anti-shift, auto-mask-dynamic, 3-panel PNG).")
    _add_window_selectors(sp)
    sp.add_argument("--baseline", required=True)
    sp.add_argument("--current", help="Optional PNG file instead of live window capture.")
    sp.add_argument("--max-diff", type=float, default=0.01)
    sp.add_argument("--tolerance", type=int, default=8)
    sp.add_argument("--max-shift", type=int, default=0, help="Subpixel/1-2px shift tolerance.")
    sp.add_argument("--min-ssim", type=float, default=None, help="Optional minimum SSIM threshold (0..1).")
    sp.add_argument("--auto-mask-dynamic", action="store_true", help="Auto-detect and mask blinking cursors/clocks.")
    sp.add_argument("--ignore-rect", action="append", default=[], help="x1,y1,x2,y2 region to mask out.")
    sp.add_argument("--out", help="Output path for diff PNG.")

    sp = sub.add_parser("wait", help="Wait for window appear/gone, control/text, or visual stability/change.")
    _add_window_selectors(sp)
    sp.add_argument("--gone", action="store_true")
    sp.add_argument("--stable", action="store_true")
    sp.add_argument("--change", action="store_true")
    sp.add_argument("--control-name")
    sp.add_argument("--text")
    sp.add_argument("--threshold", type=float, default=0.003)
    sp.add_argument("--stable-duration", type=float, default=0.8)
    sp.add_argument("--timeout", type=float, default=20.0)
    sp.add_argument("--poll", type=float, default=0.4)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("assert", help="Run a visual, layout or functional assertion.")
    _add_window_selectors(sp)
    sp.add_argument(
        "--kind",
        required=True,
        choices=[
            "window_exists",
            "window_gone",
            "control_exists",
            "control_text",
            "control_enabled",
            "text_visible",
            "visual_match",
            "template_match",
            "layout_clean",
            "no_crash",
        ],
    )
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--automation-id")
    sp.add_argument("--control-type")
    sp.add_argument("--expected")
    sp.add_argument("--exact", action="store_true")
    sp.add_argument("--text")
    sp.add_argument("--use-ocr", action="store_true")
    sp.add_argument("--strict", action="store_true", help="For layout_clean: also fail on warnings.")
    sp.add_argument("--baseline")
    sp.add_argument("--update-baseline", action="store_true")
    sp.add_argument("--max-diff", type=float, default=0.01)
    sp.add_argument("--tolerance", type=int, default=8)
    sp.add_argument("--max-shift", type=int, default=0)
    sp.add_argument("--min-ssim", type=float, default=None)
    sp.add_argument("--auto-mask-dynamic", action="store_true")
    sp.add_argument("--ignore-rect", action="append", default=[])
    sp.add_argument("--template")
    sp.add_argument("--threshold", type=float, default=0.85)
    sp.add_argument("--multi-scale", action="store_true")

    sp = sub.add_parser("run", help="Run a declarative JSON visual test scenario end-to-end.")
    sp.add_argument("scenario", help="Path to scenario JSON file.")
    sp.add_argument("--out-dir", help="Directory for screenshots, report.json, and replay.html.")
    sp.add_argument("--var", action="append", default=[], help="Variable override KEY=VALUE.")

    sp = sub.add_parser("export-scenario", help="Export recorded session steps from running daemon to a JSON scenario.")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--name")
    sp.add_argument("--out")

    sp = sub.add_parser("record", help="Launch an exe, record human clicks, and export a runnable JSON scenario.")
    sp.add_argument("--exe", required=True)
    sp.add_argument("--out", required=True)
    sp.add_argument("--arg", action="append", default=[])
    sp.add_argument("--duration", type=float, default=120.0)
    sp.add_argument("--name")

    sp = sub.add_parser("crash", help="Check for crashes / error dialogs / WER / madExcept.")
    sp.add_argument("--port", type=int, default=18765)

    sp = sub.add_parser("madexcept", help="(Compat) Capture madExcept general & call stack if open.")
    sp.add_argument("--port", type=int, default=18765)

    sp = sub.add_parser("query", help="Run SQL query via active DB-backed sandbox (e.g. firebird_sky).")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--sql", required=True)

    sp = sub.add_parser("stop", help="Stop/detach session, clean sandbox, and build replay.html.")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--kill-attached", action="store_true")
    sp.add_argument("--shutdown", action="store_true")

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "serve":
        serve(port=args.port, out_dir=args.out_dir)
        return 0
    if args.cmd == "mcp":
        from win_gui_agent.mcp_server import run_mcp_stdio

        run_mcp_stdio(out_dir=args.out_dir)
        return 0
    if args.cmd == "run":
        report = run_scenario(args.scenario, out_dir=args.out_dir, variables=_parse_kv_list(args.var))
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report.get("passed") else 2
    if args.cmd == "record":
        res = record_human_session(
            exe_path=args.exe,
            out_path=args.out,
            args=args.arg,
            duration_s=args.duration,
            scenario_name=args.name,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    try:
        if args.cmd == "health":
            res = _get(args.port, "/health")
        elif args.cmd == "windows":
            res = _post(args.port, "/windows", {"all": args.all, "include_minimized": args.include_minimized})
        elif args.cmd == "start":
            res = _post(
                args.port,
                "/start",
                {
                    "exe_path": args.exe,
                    "profile": args.profile,
                    "sandbox": args.sandbox,
                    "input_mode": args.input_mode,
                    "isolated_desktop": args.isolated_desktop,
                    "cwd": args.cwd,
                    "env": _parse_kv_list(args.env),
                    "extra_args": args.arg,
                    "seed_files": args.seed_file,
                    "isolate_appdata": args.isolate_appdata,
                    "source_fdb": args.fdb,
                    "fb_port": args.fb_port,
                    "reg_base_key": args.reg_base_key,
                    "xml_name": args.xml_name,
                    "wait_s": args.wait,
                    "capture": not args.no_capture,
                    "annotate": not args.no_annotate,
                    "grid": args.grid,
                    "ocr_enrich": args.ocr_enrich,
                    "prefer_gpu": args.prefer_gpu,
                },
            )
        elif args.cmd == "attach":
            res = _post(
                args.port,
                "/attach",
                {
                    "pid": args.pid,
                    "process_name": args.process_name,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "input_mode": args.input_mode,
                    "capture": not args.no_capture,
                    "annotate": not args.no_annotate,
                    "grid": args.grid,
                },
            )
        elif args.cmd == "inspect":
            res = _post(
                args.port,
                "/inspect",
                {
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "max_depth": args.max_depth,
                    "max_nodes": args.max_nodes,
                    "capture": not args.no_capture,
                    "annotate": not args.no_annotate,
                    "grid": args.grid,
                    "grid_step": args.grid_step,
                    "ocr_enrich": args.ocr_enrich,
                    "add_unmatched_ocr": args.add_ocr_targets,
                    "delta": args.delta,
                    "include_raw_trees": not args.compact,
                    "allow_screen_fallback": args.screen_fallback,
                    "prefer_gpu": args.prefer_gpu,
                },
            )
        elif args.cmd == "screenshot":
            res = _post(
                args.port,
                "/screenshot",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "filename": args.filename,
                    "annotate": args.annotate,
                    "grid": args.grid,
                    "grid_step": args.grid_step,
                    "crop_dwm": not args.no_crop_dwm,
                    "allow_screen_fallback": args.screen_fallback,
                    "prefer_gpu": args.prefer_gpu,
                },
            )
        elif args.cmd == "crop":
            res = _post(
                args.port,
                "/crop",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "ref": args.ref,
                    "name": args.name,
                    "x1": args.x1,
                    "y1": args.y1,
                    "x2": args.x2,
                    "y2": args.y2,
                    "pad": args.pad,
                    "zoom": args.zoom,
                    "run_ocr": args.ocr,
                    "lang": args.lang,
                },
            )
        elif args.cmd == "lint":
            res = _post(
                args.port,
                "/lint",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "use_ocr": args.ocr,
                    "check_contrast": not args.no_contrast,
                    "check_alignment": not args.no_alignment,
                },
            )
        elif args.cmd == "click":
            res = _post(
                args.port,
                "/click",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "ref": args.ref,
                    "name": args.name,
                    "automation_id": args.automation_id,
                    "control_type": args.control_type,
                    "child_hwnd": args.child_hwnd,
                    "child_idx": args.child_idx,
                    "x": args.x,
                    "y": args.y,
                    "ocr_text": args.ocr_text,
                    "image": args.image,
                    "threshold": args.threshold,
                    "lang": args.lang,
                    "double": args.double,
                    "right": args.right,
                    "middle": args.middle,
                    "input_mode": args.input_mode,
                    "self_heal": not args.no_self_heal,
                    "wait_after": args.wait,
                    "capture": not args.no_capture,
                    "annotate": not args.no_annotate,
                },
            )
        elif args.cmd == "hover":
            res = _post(
                args.port,
                "/hover",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "ref": args.ref,
                    "name": args.name,
                    "automation_id": args.automation_id,
                    "x": args.x,
                    "y": args.y,
                    "input_mode": args.input_mode,
                    "wait_after": args.wait,
                    "capture": not args.no_capture,
                },
            )
        elif args.cmd == "drag":
            res = _post(
                args.port,
                "/drag",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "from_ref": args.from_ref,
                    "to_ref": args.to_ref,
                    "x1": args.x1,
                    "y1": args.y1,
                    "x2": args.x2,
                    "y2": args.y2,
                    "steps": args.steps,
                    "duration_s": args.duration,
                    "right": args.right,
                    "input_mode": args.input_mode,
                    "wait_after": args.wait,
                    "capture": not args.no_capture,
                },
            )
        elif args.cmd == "scroll":
            res = _post(
                args.port,
                "/scroll",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "delta": args.delta,
                    "horizontal": args.horizontal,
                    "ref": args.ref,
                    "name": args.name,
                    "x": args.x,
                    "y": args.y,
                    "input_mode": args.input_mode,
                    "wait_after": args.wait,
                    "capture": not args.no_capture,
                },
            )
        elif args.cmd == "type":
            res = _post(
                args.port,
                "/type",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "ref": args.ref,
                    "name": args.name,
                    "automation_id": args.automation_id,
                    "control_type": args.control_type,
                    "child_hwnd": args.child_hwnd,
                    "child_idx": args.child_idx,
                    "x": args.x,
                    "y": args.y,
                    "text": args.text,
                    "secret": args.secret,
                    "clear": not args.no_clear,
                    "mode": args.mode,
                    "press_enter": args.enter,
                    "wait_after": args.wait,
                    "capture": not args.no_capture,
                },
            )
        elif args.cmd == "key":
            res = _post(
                args.port,
                "/key",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "ref": args.ref,
                    "child_hwnd": args.child_hwnd,
                    "key": args.key,
                    "input_mode": args.input_mode,
                    "wait_after": args.wait,
                    "capture": not args.no_capture,
                },
            )
        elif args.cmd == "menu":
            action = "invoke" if args.invoke else "list"
            res = _post(
                args.port,
                "/menu",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "menu_action": action,
                    "path": args.invoke or "",
                    "wait_after": args.wait,
                    "capture": not args.no_capture,
                },
            )
        elif args.cmd == "window":
            res = _post(
                args.port,
                "/window",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "window_action": args.action,
                    "x": args.x,
                    "y": args.y,
                    "w": args.w,
                    "h": args.h,
                    "capture": not args.no_capture,
                },
            )
        elif args.cmd == "select":
            res = _post(
                args.port,
                "/select",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "ref": args.ref,
                    "name": args.name,
                    "automation_id": args.automation_id,
                    "control_type": args.control_type,
                    "option": args.option,
                    "capture": not args.no_capture,
                },
            )
        elif args.cmd == "checkbox":
            res = _post(
                args.port,
                "/checkbox",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "ref": args.ref,
                    "name": args.name,
                    "automation_id": args.automation_id,
                    "checked": not args.unchecked,
                    "capture": not args.no_capture,
                },
            )
        elif args.cmd == "table":
            res = _post(
                args.port,
                "/table",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "ref": args.ref,
                    "name": args.name,
                    "automation_id": args.automation_id,
                    "use_ocr_fallback": not args.no_ocr_fallback,
                    "max_rows": args.max_rows,
                },
            )
        elif args.cmd == "file-dialog":
            res = _post(args.port, "/file-dialog", {"file_path": args.path, "confirm_button": args.confirm})
        elif args.cmd == "clipboard":
            payload = {"clipboard_action": "set", "text": args.set_text} if args.set_text is not None else {"clipboard_action": "get"}
            res = _post(args.port, "/clipboard", payload)
        elif args.cmd == "ocr":
            res = _post(
                args.port,
                "/ocr",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "image": args.image,
                    "query": args.query,
                    "lang": args.lang,
                },
            )
        elif args.cmd == "find-image":
            res = _post(
                args.port,
                "/find-image",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "template": args.template,
                    "threshold": args.threshold,
                    "max_matches": args.max_matches,
                    "multi_scale": args.multi_scale,
                },
            )
        elif args.cmd == "diff":
            res = _post(
                args.port,
                "/diff",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "baseline": args.baseline,
                    "current": args.current,
                    "max_diff_ratio": args.max_diff,
                    "channel_tolerance": args.tolerance,
                    "max_shift_px": args.max_shift,
                    "min_ssim": args.min_ssim,
                    "auto_mask_dynamic": args.auto_mask_dynamic,
                    "ignore_rects": _parse_ignore_rects(args.ignore_rect),
                    "out_path": args.out,
                },
            )
        elif args.cmd == "wait":
            res = _post(
                args.port,
                "/wait",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "gone": args.gone,
                    "stable": args.stable,
                    "change": args.change,
                    "control_name": args.control_name,
                    "text": args.text,
                    "threshold": args.threshold,
                    "stable_duration_s": args.stable_duration,
                    "timeout_s": args.timeout,
                    "poll_s": args.poll,
                    "capture": not args.no_capture,
                },
            )
        elif args.cmd == "assert":
            res = _post(
                args.port,
                "/assert",
                {
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "kind": args.kind,
                    "ref": args.ref,
                    "name": args.name,
                    "automation_id": args.automation_id,
                    "control_type": args.control_type,
                    "expected": args.expected,
                    "exact": args.exact,
                    "text": args.text,
                    "use_ocr": args.use_ocr,
                    "strict": args.strict,
                    "baseline": args.baseline,
                    "update_baseline": args.update_baseline,
                    "max_diff_ratio": args.max_diff,
                    "channel_tolerance": args.tolerance,
                    "max_shift_px": args.max_shift,
                    "min_ssim": args.min_ssim,
                    "auto_mask_dynamic": args.auto_mask_dynamic,
                    "ignore_rects": _parse_ignore_rects(args.ignore_rect),
                    "template": args.template,
                    "threshold": args.threshold,
                    "multi_scale": args.multi_scale,
                },
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("passed") else 2
        elif args.cmd == "export-scenario":
            res = _post(args.port, "/export-scenario", {"name": args.name, "out_path": args.out})
        elif args.cmd == "crash":
            res = _post(args.port, "/crash", {})
        elif args.cmd == "madexcept":
            res = _post(args.port, "/madexcept", {})
        elif args.cmd == "query":
            res = _post(args.port, "/query", {"sql": args.sql})
        elif args.cmd == "stop":
            res = _post(args.port, "/stop", {"kill_attached": args.kill_attached, "shutdown_daemon": args.shutdown})
        else:
            raise ValueError(f"Comando desconhecido: {args.cmd}")

        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
