# -*- coding: utf-8 -*-
"""CLI client for WinGuiAgent v1.0 (multi-session daemon client, runner, A/B compare-builds, recorder v2, prune & MCP)."""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from win_gui_agent import __version__


def compare_builds(*args: Any, **kwargs: Any) -> Any:
    from win_gui_agent.compare_builds import compare_builds as _fn

    return _fn(*args, **kwargs)


def serve(*args: Any, **kwargs: Any) -> Any:
    from win_gui_agent.daemon import serve as _fn

    return _fn(*args, **kwargs)


def format_doctor_text(*args: Any, **kwargs: Any) -> Any:
    from win_gui_agent.doctor import format_doctor_text as _fn

    return _fn(*args, **kwargs)


def run_doctor(*args: Any, **kwargs: Any) -> Any:
    from win_gui_agent.doctor import run_doctor as _fn

    return _fn(*args, **kwargs)


def record_human_session(*args: Any, **kwargs: Any) -> Any:
    from win_gui_agent.recorder import record_human_session as _fn

    return _fn(*args, **kwargs)


def run_scenario(*args: Any, **kwargs: Any) -> Any:
    from win_gui_agent.runner import run_scenario as _fn

    return _fn(*args, **kwargs)


def prune_orphans(*args: Any, **kwargs: Any) -> Any:
    from win_gui_agent.sandboxes import prune_orphans as _fn

    return _fn(*args, **kwargs)


_ACTIVE_BASE_URL: str = ""
_ACTIVE_AUTH_TOKEN: str | None = None


def _auth_headers(token: str | None = None, *, is_json: bool = False) -> dict[str, str]:
    headers: dict[str, str] = {}
    if is_json:
        headers["Content-Type"] = "application/json"
    eff = token if token is not None else (_ACTIVE_AUTH_TOKEN if _ACTIVE_AUTH_TOKEN is not None else os.environ.get("WINGUI_AUTH_TOKEN", ""))
    tok = (eff or "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    return headers


def _resolve_daemon_url(port: int, base_url: str | None = None) -> str:
    raw = (base_url or _ACTIVE_BASE_URL or os.environ.get("WINGUI_DAEMON_URL", "")).strip().rstrip("/")
    if raw:
        parsed = urllib.parse.urlparse(raw)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"URL de daemon invalida (esperado http:// ou https://): {raw!r}")
        return raw
    return f"http://127.0.0.1:{int(port)}"


def _post(
    port: int,
    path: str,
    payload: dict[str, Any],
    token: str | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    url = f"{_resolve_daemon_url(port, base_url)}{path}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=_auth_headers(token, is_json=True), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=220) as resp:  # nosec B310 - scheme validated in _resolve_daemon_url
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} em {path}: {body}") from exc


def _get(
    port: int,
    path: str,
    token: str | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    url = f"{_resolve_daemon_url(port, base_url)}{path}"
    req = urllib.request.Request(url, headers=_auth_headers(token, is_json=False), method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - scheme validated in _resolve_daemon_url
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


def _parse_viewports(items: list[str] | None) -> list[Any] | None:
    if not items:
        return None
    out: list[Any] = []
    for it in items:
        s = it.strip().lower()
        if s == "maximize":
            out.append("maximize")
        elif "x" in s:
            w, h = s.split("x", 1)
            out.append([int(w), int(h)])
        else:
            raise ValueError(f"Formato esperado WxH ou 'maximize' para --viewport, recebido: {it!r}")
    return out


def _add_session_opts(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--url", default=None, help="Remote daemon base URL (e.g. http://<sandbox-ip>:18765 or WINGUI_DAEMON_URL).")
    sp.add_argument("--auth-token", default=None, help="Optional Bearer token (or WINGUI_AUTH_TOKEN).")
    sp.add_argument("--session", default="default", help="Named session ID (default='default').")


def _add_window_selectors(sp: argparse.ArgumentParser) -> None:
    _add_session_opts(sp)
    sp.add_argument("--hwnd", type=int)
    sp.add_argument("--cls")
    sp.add_argument("--title")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="win-gui-agent",
        description="Generic AI-first visual testing, auditing, A/B regression & GUI automation platform for Windows.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("serve", help="Start multi-session HTTP daemon + Interactive Live Monitor web UI.")
    sp.add_argument("--host", default="127.0.0.1", help="Bind address (default 127.0.0.1; non-loopback requires auth token).")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--out-dir", required=True)
    sp.add_argument("--auth-token", default=None, help="Optional Bearer token (or set WINGUI_AUTH_TOKEN).")
    sp.add_argument("--security-mode", choices=["read_only", "test_sandbox", "interactive", "admin"], default=None)
    sp.add_argument("--max-sessions", type=int, default=None)
    sp.add_argument("--allowed-write-root", action="append", default=None, help="Extra directory allowed for baseline/export writes.")

    sp = sub.add_parser("mcp", help="Start stdio MCP (Model Context Protocol) server for AI agents (37 tools).")
    sp.add_argument("--out-dir", default=None)

    sp = sub.add_parser("doctor", help="Diagnose Windows environment, dependencies, OCR, WGC, DPI, UAC & MCP readiness.")
    sp.add_argument("--port", type=int, default=18765, help="Daemon port to check availability.")
    sp.add_argument("--json", action="store_true", dest="as_json", help="Emit machine-readable JSON output.")
    sp.add_argument("--fast", action="store_true", help="Skip PowerShell WinRT probe for ultra-fast check.")

    sp = sub.add_parser("studio", help="Start WinGuiAgent Autonomous Studio Web UI (Dashboard, Chat, Visual Monitor, Tasks, Settings).")
    sp.add_argument("--host", default="127.0.0.1", help="Bind address (default 127.0.0.1).")
    sp.add_argument("--port", type=int, default=18766, help="HTTP port for Studio Web UI (default 18766).")
    sp.add_argument("--auth-token", default="", help="Optional Bearer token.")
    sp.add_argument("--workspace", default="", help="Optional workspace directory for memory, logs, and sandbox files.")
    sp.add_argument("--preview", action="store_true", help="Enable iframe/reverse-proxy preview headers.")

    sp = sub.add_parser("agent", help="Plan or run a natural-language autonomous task via WinGuiPlatform.")
    sp.add_argument("goal", nargs="?", default="", help="Natural-language automation goal.")
    sp.add_argument("--goal", dest="goal_opt", default="", help="Natural-language automation goal (flag alternative).")
    sp.add_argument("--plan-only", action="store_true", help="Generate and print structured TaskPlan without executing.")
    sp.add_argument("--security-mode", choices=["read_only", "test_sandbox", "interactive", "admin"], default="interactive")
    sp.add_argument("--workspace", default="", help="Optional workspace directory.")
    sp.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output (always JSON for agent command).")

    sp = sub.add_parser("preview", help="Open floating non-stealing Picture-in-Picture (PiP) monitor or browser live stream.")
    _add_session_opts(sp)
    sp.add_argument("--fps", type=float, default=4.0, help="Live refresh rate (0.5 - 15 FPS).")
    sp.add_argument("--width", type=int, default=520)
    sp.add_argument("--height", type=int, default=360)
    sp.add_argument("--browser", action="store_true", help="Open full web viewer in browser instead of floating PiP window.")
    sp.add_argument("--no-topmost", action="store_true", help="Do not pin PiP window always-on-top.")

    sp = sub.add_parser("sandbox-launch", help="Generate .wsb and launch an isolated Windows Sandbox running WinGuiAgent daemon.")
    sp.add_argument("--exe", default="", help="Optional host executable whose folder will be mapped read-only into Sandbox.")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--memory-mb", type=int, default=4096)
    sp.add_argument("--vgpu", choices=["Default", "Enable", "Disable"], default="Default")
    sp.add_argument("--wait-ready-s", type=float, default=90.0)
    sp.add_argument("--dry-run", action="store_true", help="Only generate .wsb and bootstrap.ps1 without launching WindowsSandbox.exe.")
    sp.add_argument("--open-preview", choices=["none", "pip", "browser"], default="none")

    sp = sub.add_parser("health", help="Check daemon health, UIPI status, and latest perf metrics.")
    _add_session_opts(sp)

    sp = sub.add_parser("sessions", help="List all active named sessions in the daemon.")
    sp.add_argument("--port", type=int, default=18765)

    sp = sub.add_parser("windows", help="List visible windows (session or all desktop windows).")
    _add_session_opts(sp)
    sp.add_argument("--all", action="store_true")
    sp.add_argument("--include-minimized", action="store_true")

    sp = sub.add_parser("start", help="Launch ANY Windows executable (optional sandbox, isolated desktop, no_steal, auto-wait, video).")
    _add_session_opts(sp)
    sp.add_argument("--exe", help="Path or command name of executable.")
    sp.add_argument("--profile", help="Optional JSON profile path.")
    sp.add_argument("--sandbox", choices=["none", "tempdir", "sqlite", "config_backup", "firebird_sky", "windows_sandbox"])
    sp.add_argument("--input-mode", choices=["auto", "background", "uia", "foreground"], default="auto")
    sp.add_argument("--allow-steal", action="store_true", help="Disable no_steal guard to allow foreground/SendInput on primary desktop.")
    sp.add_argument("--remote-url", default=None, help="Bind this session to a remote WinGuiAgent daemon (Windows Sandbox/VM).")
    sp.add_argument("--auto-wait", type=float, default=0.0, help="Playwright-style default auto-wait timeout (seconds).")
    sp.add_argument("--isolated-desktop", action="store_true", help="Run inside a dedicated CreateDesktopW desktop.")
    sp.add_argument("--record-video", action="store_true", help="Continuously capture session.gif (and .mp4 if ffmpeg exists).")
    sp.add_argument("--video-fps", type=float, default=3.0)
    sp.add_argument("--cwd")
    sp.add_argument("--env", action="append", default=[])
    sp.add_argument("--arg", action="append", default=[])
    sp.add_argument("--seed-file", action="append", default=[])
    sp.add_argument("--isolate-appdata", action="store_true")
    sp.add_argument("--sqlite-db", help="Disposable SQLite .db/.sqlite file -> auto-enables sqlite sandbox.")
    sp.add_argument("--config-file", action="append", default=[], help="Config file to backup & restore -> config_backup sandbox.")
    sp.add_argument("--config-reg-key", action="append", default=[], help="HKCU registry key to backup & restore.")
    sp.add_argument("--fdb", help="Source Firebird .fdb -> auto-enables firebird_sky sandbox.")
    sp.add_argument("--fb-port", type=int)
    sp.add_argument("--reg-base-key")
    sp.add_argument("--xml-name")
    sp.add_argument("--wait", type=float, default=2.0)
    sp.add_argument("--no-capture", action="store_true")
    sp.add_argument("--no-annotate", action="store_true")
    sp.add_argument("--grid", action="store_true")
    sp.add_argument("--ocr-enrich", action="store_true")
    sp.add_argument("--prefer-gpu", action="store_true")
    sp.add_argument("--fast", action="store_true", help="Skip recursive UIA tree walk for ultra-fast Win32/Delphi startup.")

    sp = sub.add_parser("attach", help="Attach to an already-running app (does not kill it on stop).")
    _add_session_opts(sp)
    sp.add_argument("--pid", type=int)
    sp.add_argument("--process", dest="process_name")
    sp.add_argument("--cls")
    sp.add_argument("--title")
    sp.add_argument("--input-mode", choices=["auto", "background", "uia", "foreground"], default="auto")
    sp.add_argument("--allow-steal", action="store_true", help="Disable no_steal guard to allow foreground/SendInput on primary desktop.")
    sp.add_argument("--remote-url", default=None, help="Attach to an app running on a remote WinGuiAgent daemon.")
    sp.add_argument("--auto-wait", type=float, default=0.0)
    sp.add_argument("--no-capture", action="store_true")
    sp.add_argument("--no-annotate", action="store_true")
    sp.add_argument("--grid", action="store_true")

    sp = sub.add_parser("inspect", help="Inspect windows, unified SoM elements (with optional OCR fusion & delta), and screenshots.")
    _add_session_opts(sp)
    sp.add_argument("--cls")
    sp.add_argument("--title")
    sp.add_argument("--max-depth", type=int, default=5)
    sp.add_argument("--max-nodes", type=int, default=120)
    sp.add_argument("--no-capture", action="store_true")
    sp.add_argument("--no-annotate", action="store_true")
    sp.add_argument("--grid", action="store_true")
    sp.add_argument("--grid-step", type=int, default=100)
    sp.add_argument("--ocr-enrich", action="store_true")
    sp.add_argument("--add-ocr-targets", action="store_true")
    sp.add_argument("--delta", action="store_true")
    sp.add_argument("--compact", action="store_true")
    sp.add_argument("--fast", action="store_true", help="Win32-only fast inspection (skips slow UIA recursion on Delphi/VCL).")
    sp.add_argument("--screen-fallback", action="store_true")
    sp.add_argument("--prefer-gpu", action="store_true")

    sp = sub.add_parser("screenshot", help="Capture PNG (plus optional SoM / grid / GPU WGC backend).")
    _add_window_selectors(sp)
    sp.add_argument("--filename")
    sp.add_argument("--annotate", action="store_true")
    sp.add_argument("--grid", action="store_true")
    sp.add_argument("--grid-step", type=int, default=100)
    sp.add_argument("--no-crop-dwm", action="store_true")
    sp.add_argument("--screen-fallback", action="store_true")
    sp.add_argument("--prefer-gpu", action="store_true")

    sp = sub.add_parser("crop", help="Zoom/crop a sub-region or around an element ref.")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--x1", type=int)
    sp.add_argument("--y1", type=int)
    sp.add_argument("--x2", type=int)
    sp.add_argument("--y2", type=int)
    sp.add_argument("--pad", type=int, default=12)
    sp.add_argument("--zoom", type=float, default=1.5)
    sp.add_argument("--ocr", action="store_true")
    sp.add_argument("--lang", default="auto")

    sp = sub.add_parser("lint", help="Run automated Visual Layout Linter.")
    _add_window_selectors(sp)
    sp.add_argument("--ocr", action="store_true")
    sp.add_argument("--no-contrast", action="store_true")
    sp.add_argument("--no-alignment", action="store_true")

    sp = sub.add_parser("responsive-audit", help="Resize window across multiple viewports and lint layout at each size.")
    _add_window_selectors(sp)
    sp.add_argument("--viewport", action="append", default=[], help="WxH (e.g. 1024x768) or 'maximize' (repeatable).")
    sp.add_argument("--ocr", action="store_true")
    sp.add_argument("--no-restore", action="store_true")

    sp = sub.add_parser("a11y-audit", help="Run accessibility & keyboard Tab-order audit.")
    _add_window_selectors(sp)
    sp.add_argument("--max-tabs", type=int, default=25)
    sp.add_argument("--no-tab-order", action="store_true")

    sp = sub.add_parser("perf", help="Get RAM, GDI/USER handle, CPU, latency & UIPI diagnostics for the session.")
    _add_session_opts(sp)

    sp = sub.add_parser("approve-baseline", help="Approve/overwrite a baseline PNG with current window or screenshot.")
    _add_window_selectors(sp)
    sp.add_argument("--baseline", required=True)
    sp.add_argument("--current")

    sp = sub.add_parser("diff-sessions", help="Visually diff two concurrent named sessions side-by-side.")
    sp.add_argument("--port", type=int, default=18765)
    sp.add_argument("--session-a", default="default")
    sp.add_argument("--session-b", required=True)
    sp.add_argument("--max-diff", type=float, default=0.01)
    sp.add_argument("--max-shift", type=int, default=1)
    sp.add_argument("--min-ssim", type=float, default=None)
    sp.add_argument("--out")

    sp = sub.add_parser("compare-builds", help="Run same scenario on OLD vs NEW exe and build A/B visual regression report.")
    sp.add_argument("--old", required=True, help="Path to old/baseline executable.")
    sp.add_argument("--new", required=True, help="Path to new/candidate executable.")
    sp.add_argument("--scenario", required=True, help="Path to JSON scenario.")
    sp.add_argument("--out-dir")
    sp.add_argument("--max-diff", type=float, default=0.01)
    sp.add_argument("--max-shift", type=int, default=1)
    sp.add_argument("--min-ssim", type=float, default=0.97)
    sp.add_argument("--var", action="append", default=[])
    sp.add_argument("--junit", help="Optional JUnit XML output path.")

    sp = sub.add_parser("click", help="Self-healing click with Auto-Wait.")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--automation-id")
    sp.add_argument("--control-type")
    sp.add_argument("--child-hwnd", type=int)
    sp.add_argument("--child-idx", type=int)
    sp.add_argument("--x", type=int)
    sp.add_argument("--y", type=int)
    sp.add_argument("--ocr-text")
    sp.add_argument("--image")
    sp.add_argument("--threshold", type=float, default=0.85)
    sp.add_argument("--lang", default="auto")
    sp.add_argument("--double", action="store_true")
    sp.add_argument("--right", action="store_true")
    sp.add_argument("--middle", action="store_true")
    sp.add_argument("--input-mode", choices=["auto", "background", "uia", "foreground"])
    sp.add_argument("--timeout", type=float, default=None, help="Auto-wait timeout in seconds.")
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

    sp = sub.add_parser("type", help="Type text into a control or window (with Auto-Wait).")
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
    sp.add_argument("--timeout", type=float, default=None)
    sp.add_argument("--enter", action="store_true")
    sp.add_argument("--wait", type=float, default=0.4)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("key", help="Send a virtual key or modifier chord.")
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

    sp = sub.add_parser("window", help="Manage window state/geometry.")
    _add_window_selectors(sp)
    sp.add_argument("--action", required=True, choices=["move", "resize", "bounds", "maximize", "minimize", "restore", "focus", "close"])
    sp.add_argument("--x", type=int)
    sp.add_argument("--y", type=int)
    sp.add_argument("--w", type=int)
    sp.add_argument("--h", type=int)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("select", help="Select an option in a ComboBox or ListBox (with Auto-Wait).")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--automation-id")
    sp.add_argument("--control-type")
    sp.add_argument("--option", required=True)
    sp.add_argument("--timeout", type=float, default=None)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("checkbox", help="Idempotently check or uncheck a CheckBox (with Auto-Wait).")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--automation-id")
    sp.add_argument("--unchecked", action="store_true")
    sp.add_argument("--timeout", type=float, default=None)
    sp.add_argument("--no-capture", action="store_true")

    sp = sub.add_parser("table", help="Read structured headers & rows from a DataGrid/ListView (with OCR fallback).")
    _add_window_selectors(sp)
    sp.add_argument("--ref", type=int)
    sp.add_argument("--name")
    sp.add_argument("--automation-id")
    sp.add_argument("--no-ocr-fallback", action="store_true")
    sp.add_argument("--max-rows", type=int, default=100)

    sp = sub.add_parser("file-dialog", help="Fill and confirm a standard Windows #32770 Open/Save dialog.")
    _add_session_opts(sp)
    sp.add_argument("--path", required=True)
    sp.add_argument("--confirm")

    sp = sub.add_parser("clipboard", help="Read or write Windows clipboard text.")
    _add_session_opts(sp)
    sp.add_argument("--set", dest="set_text")

    sp = sub.add_parser("ocr", help="Run persistent native Windows WinRT OCR.")
    _add_window_selectors(sp)
    sp.add_argument("--image")
    sp.add_argument("--query")
    sp.add_argument("--lang", default="auto")

    sp = sub.add_parser("find-image", help="Locate template image via exact FFT matching (multi-scale & alpha mask).")
    _add_window_selectors(sp)
    sp.add_argument("--template", required=True)
    sp.add_argument("--threshold", type=float, default=0.85)
    sp.add_argument("--max-matches", type=int, default=5)
    sp.add_argument("--multi-scale", action="store_true")

    sp = sub.add_parser("diff", help="Perceptual & pixel visual diff (SSIM, anti-shift, auto-mask-dynamic).")
    _add_window_selectors(sp)
    sp.add_argument("--baseline", required=True)
    sp.add_argument("--current")
    sp.add_argument("--max-diff", type=float, default=0.01)
    sp.add_argument("--tolerance", type=int, default=8)
    sp.add_argument("--max-shift", type=int, default=0)
    sp.add_argument("--min-ssim", type=float, default=None)
    sp.add_argument("--auto-mask-dynamic", action="store_true")
    sp.add_argument("--ignore-rect", action="append", default=[])
    sp.add_argument("--out")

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

    sp = sub.add_parser("assert", help="Run a visual, layout, responsive, a11y, perf or functional assertion.")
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
            "responsive_clean",
            "a11y_clean",
            "perf_budget",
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
    sp.add_argument("--strict", action="store_true")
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
    sp.add_argument("--viewport", action="append", default=[])
    sp.add_argument("--max-tabs", type=int, default=25)
    sp.add_argument("--max-ram-mb", type=float, default=None)
    sp.add_argument("--max-gdi-handles", type=int, default=None)
    sp.add_argument("--max-user-handles", type=int, default=None)
    sp.add_argument("--max-ram-growth-mb", type=float, default=None)
    sp.add_argument("--max-gdi-growth", type=int, default=None)

    sp = sub.add_parser("run", help="Run a declarative JSON visual test scenario end-to-end.")
    sp.add_argument("scenario")
    sp.add_argument("--out-dir")
    sp.add_argument("--var", action="append", default=[])
    sp.add_argument("--junit", help="Optional JUnit XML output path.")
    sp.add_argument("--gif", action="store_true", help="Compile animated session.gif from step screenshots.")

    sp = sub.add_parser("export-scenario", help="Export recorded session steps from running daemon to a JSON scenario.")
    _add_session_opts(sp)
    sp.add_argument("--name")
    sp.add_argument("--out")

    sp = sub.add_parser("batch", help="Execute multiple GUI actions in a single fast round-trip (skips intermediate captures).")
    _add_session_opts(sp)
    sp.add_argument("--steps-json", help="Inline JSON array of step objects, e.g. '[{\"action\":\"type\",...}]'.")
    sp.add_argument("--file", dest="steps_file", help="Path to JSON file containing a steps array (or {steps:[...]}).")
    sp.add_argument("--fast", action="store_true", help="Enable Win32-first fast mode & shorter waits inside batch.")
    sp.add_argument("--no-capture-last", action="store_true", help="Do not capture a final inspect screenshot after batch.")
    sp.add_argument("--continue-on-error", action="store_true", help="Continue remaining steps if a step fails.")

    sp = sub.add_parser("record", help="Launch exe, record human clicks + keyboard (+ F9 baseline) -> JSON scenario.")
    sp.add_argument("--exe", required=True)
    sp.add_argument("--out", required=True)
    sp.add_argument("--arg", action="append", default=[])
    sp.add_argument("--duration", type=float, default=120.0)
    sp.add_argument("--name")

    sp = sub.add_parser("prune", help="Clean up orphaned gui_agent_* temp folders and stale temp registry keys.")
    sp.add_argument("--max-age-hours", type=float, default=2.0)
    sp.add_argument("--root", action="append", default=[])
    sp.add_argument("--reg-base-key", action="append", default=[])

    sp = sub.add_parser("crash", help="Check for crashes / error dialogs / WER / madExcept.")
    _add_session_opts(sp)

    sp = sub.add_parser("madexcept", help="(Compat) Capture madExcept general & call stack if open.")
    _add_session_opts(sp)

    sp = sub.add_parser("query", help="Run SQL query via active DB-backed sandbox (sqlite / firebird_sky).")
    _add_session_opts(sp)
    sp.add_argument("--sql", required=True)

    sp = sub.add_parser("stop", help="Stop/detach session, clean sandbox/desktop, save GIF & build replay.html.")
    _add_session_opts(sp)
    sp.add_argument("--kill-attached", action="store_true")
    sp.add_argument("--shutdown", action="store_true")

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "serve":
        serve(
            port=args.port,
            out_dir=args.out_dir,
            host=args.host,
            auth_token=args.auth_token,
            security_mode=args.security_mode,
            max_sessions=args.max_sessions,
            allowed_write_roots=args.allowed_write_root,
        )
        return 0
    if args.cmd == "mcp":
        from win_gui_agent.mcp_server import run_mcp_stdio

        run_mcp_stdio(out_dir=args.out_dir)
        return 0
    if args.cmd == "doctor":
        rep = run_doctor(port=args.port, check_winrt=not args.fast)
        if args.as_json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        else:
            print(format_doctor_text(rep))
        return 0 if rep["ok"] else 1
    if args.cmd == "preview":
        from win_gui_agent.live_pip import open_live_preview, run_pip_window

        base_u = _resolve_daemon_url(args.port, args.url)
        tok = (args.auth_token or os.environ.get("WINGUI_AUTH_TOKEN", "")).strip()
        if args.browser:
            info = open_live_preview("browser", base_u, session=args.session, token=tok, fps=args.fps)
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return 0
        return run_pip_window(
            base_u,
            session=args.session,
            token=tok,
            fps=args.fps,
            width=args.width,
            height=args.height,
            topmost=not args.no_topmost,
        )
    if args.cmd == "sandbox-launch":
        from win_gui_agent.config import WindowsSandboxConfig
        from win_gui_agent.live_pip import open_live_preview
        from win_gui_agent.sandboxes.windows_sandbox import WindowsSandboxProvider

        cfg = WindowsSandboxConfig(
            vgpu=args.vgpu,
            memory_mb=args.memory_mb,
            port=args.port,
            wait_ready_s=args.wait_ready_s,
        )
        sb = WindowsSandboxProvider(cfg, exe_path=args.exe)
        info = sb.prepare(launch=not args.dry_run, wait_ready=not args.dry_run)
        info["auth_token"] = sb.auth_token
        if info.get("remote_url") and args.open_preview != "none":
            info["live_viewer"] = open_live_preview(
                args.open_preview,
                str(info["remote_url"]),
                session="default",
                token=sb.auth_token,
            )
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "run":
        report = run_scenario(
            args.scenario,
            out_dir=args.out_dir,
            variables=_parse_kv_list(args.var),
            junit_path=args.junit,
            record_gif=args.gif,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report.get("passed") else 2
    if args.cmd == "compare-builds":
        report = compare_builds(
            old_exe=args.old,
            new_exe=args.new,
            scenario=args.scenario,
            out_dir=args.out_dir,
            max_diff_ratio=args.max_diff,
            max_shift_px=args.max_shift,
            min_ssim=args.min_ssim,
            variables=_parse_kv_list(args.var),
            junit_path=args.junit,
        )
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
    if args.cmd == "prune":
        res = prune_orphans(
            roots=args.root or None,
            max_age_hours=args.max_age_hours,
            reg_base_keys=args.reg_base_key or None,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "studio":
        from win_gui_agent.studio_server import serve_studio

        serve_studio(
            host=args.host,
            port=args.port,
            auth_token=args.auth_token,
            workspace_dir=args.workspace or None,
            preview_mode=bool(args.preview),
        )
        return 0
    if args.cmd == "agent":
        from win_gui_agent.config import WinGuiSettings
        from win_gui_agent.platform import WinGuiPlatform

        effective_goal = (args.goal_opt or args.goal or "").strip()
        if not effective_goal:
            print(json.dumps({"error": "Informe o objetivo via argumento posicional ou --goal."}, ensure_ascii=False))
            return 2

        settings = WinGuiSettings.load(cli_overrides={"security_mode": args.security_mode})
        plat = WinGuiPlatform(settings=settings, workspace_root=args.workspace or None)
        try:
            if args.plan_only:
                plan = plat.orchestrator.plan_task(effective_goal)
                print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2))
                return 0
            task = plat.orchestrator.start_task(effective_goal)
            print(json.dumps(task.to_dict(), ensure_ascii=False, indent=2))
            return 0 if str(task.status).upper() == "COMPLETED" else 2
        finally:
            plat.shutdown()

    sess = getattr(args, "session", "default")
    global _ACTIVE_BASE_URL, _ACTIVE_AUTH_TOKEN
    prev_url, prev_tok = _ACTIVE_BASE_URL, _ACTIVE_AUTH_TOKEN
    _ACTIVE_BASE_URL = (getattr(args, "url", None) or "").strip()
    _ACTIVE_AUTH_TOKEN = getattr(args, "auth_token", None)
    try:
        if args.cmd == "health":
            res = _get(args.port, f"/health?session={urllib.parse.quote(sess)}")
        elif args.cmd == "sessions":
            res = _get(args.port, "/sessions")
        elif args.cmd == "windows":
            res = _post(args.port, "/windows", {"session": sess, "all": args.all, "include_minimized": args.include_minimized})
        elif args.cmd == "start":
            start_payload: dict[str, Any] = {
                "session": sess,
                "exe_path": args.exe,
                "profile": args.profile,
                "sandbox": args.sandbox,
                "input_mode": args.input_mode,
                "no_steal": not bool(args.allow_steal),
                "auto_wait_s": args.auto_wait,
                "isolated_desktop": args.isolated_desktop,
                "record_video": args.record_video,
                "video_fps": args.video_fps,
                "cwd": args.cwd,
                "env": _parse_kv_list(args.env),
                "extra_args": args.arg,
                "seed_files": args.seed_file,
                "isolate_appdata": args.isolate_appdata,
                "sqlite_db": args.sqlite_db,
                "config_files": args.config_file,
                "config_reg_keys": args.config_reg_key,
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
                "fast": args.fast,
            }
            if args.remote_url:
                start_payload["remote_url"] = args.remote_url
                if args.auth_token:
                    start_payload["auth_token"] = args.auth_token
            res = _post(args.port, "/start", start_payload)
        elif args.cmd == "attach":
            attach_payload: dict[str, Any] = {
                "session": sess,
                "pid": args.pid,
                "process_name": args.process_name,
                "window_cls": args.cls,
                "window_title": args.title,
                "input_mode": args.input_mode,
                "no_steal": not bool(args.allow_steal),
                "auto_wait_s": args.auto_wait,
                "capture": not args.no_capture,
                "annotate": not args.no_annotate,
                "grid": args.grid,
            }
            if args.remote_url:
                attach_payload["remote_url"] = args.remote_url
                if args.auth_token:
                    attach_payload["auth_token"] = args.auth_token
            res = _post(args.port, "/attach", attach_payload)
        elif args.cmd == "inspect":
            res = _post(
                args.port,
                "/inspect",
                {
                    "session": sess,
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
                    "fast": args.fast,
                },
            )
        elif args.cmd == "screenshot":
            res = _post(
                args.port,
                "/screenshot",
                {
                    "session": sess,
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
                    "fast": args.fast,
                },
            )
        elif args.cmd == "crop":
            res = _post(
                args.port,
                "/crop",
                {
                    "session": sess,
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
                    "session": sess,
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "use_ocr": args.ocr,
                    "check_contrast": not args.no_contrast,
                    "check_alignment": not args.no_alignment,
                },
            )
        elif args.cmd == "responsive-audit":
            res = _post(
                args.port,
                "/responsive-audit",
                {
                    "session": sess,
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "viewports": _parse_viewports(args.viewport),
                    "use_ocr": args.ocr,
                    "restore_original": not args.no_restore,
                },
            )
        elif args.cmd == "a11y-audit":
            res = _post(
                args.port,
                "/a11y-audit",
                {
                    "session": sess,
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "max_tabs": args.max_tabs,
                    "check_tab_order": not args.no_tab_order,
                },
            )
        elif args.cmd == "perf":
            res = _post(args.port, "/perf", {"session": sess})
        elif args.cmd == "approve-baseline":
            res = _post(
                args.port,
                "/approve-baseline",
                {
                    "session": sess,
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "baseline": args.baseline,
                    "current": args.current,
                },
            )
        elif args.cmd == "diff-sessions":
            res = _post(
                args.port,
                "/diff-sessions",
                {
                    "session_a": args.session_a,
                    "session_b": args.session_b,
                    "max_diff_ratio": args.max_diff,
                    "max_shift_px": args.max_shift,
                    "min_ssim": args.min_ssim,
                    "out_path": args.out,
                },
            )
        elif args.cmd == "click":
            res = _post(
                args.port,
                "/click",
                {
                    "session": sess,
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
                    "timeout_s": args.timeout,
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
                    "session": sess,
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
                    "session": sess,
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
                    "session": sess,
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
                    "session": sess,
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
                    "timeout_s": args.timeout,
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
                    "session": sess,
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
                    "session": sess,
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
                    "session": sess,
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
                    "session": sess,
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "ref": args.ref,
                    "name": args.name,
                    "automation_id": args.automation_id,
                    "control_type": args.control_type,
                    "option": args.option,
                    "timeout_s": args.timeout,
                    "capture": not args.no_capture,
                },
            )
        elif args.cmd == "checkbox":
            res = _post(
                args.port,
                "/checkbox",
                {
                    "session": sess,
                    "hwnd": args.hwnd,
                    "window_cls": args.cls,
                    "window_title": args.title,
                    "ref": args.ref,
                    "name": args.name,
                    "automation_id": args.automation_id,
                    "checked": not args.unchecked,
                    "timeout_s": args.timeout,
                    "capture": not args.no_capture,
                },
            )
        elif args.cmd == "table":
            res = _post(
                args.port,
                "/table",
                {
                    "session": sess,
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
            res = _post(args.port, "/file-dialog", {"session": sess, "file_path": args.path, "confirm_button": args.confirm})
        elif args.cmd == "clipboard":
            payload = {"session": sess, "clipboard_action": "set", "text": args.set_text} if args.set_text is not None else {"session": sess, "clipboard_action": "get"}
            res = _post(args.port, "/clipboard", payload)
        elif args.cmd == "ocr":
            res = _post(
                args.port,
                "/ocr",
                {
                    "session": sess,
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
                    "session": sess,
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
                    "session": sess,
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
                    "session": sess,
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
                    "session": sess,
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
                    "viewports": _parse_viewports(args.viewport),
                    "max_tabs": args.max_tabs,
                    "max_ram_mb": args.max_ram_mb,
                    "max_gdi_handles": args.max_gdi_handles,
                    "max_user_handles": args.max_user_handles,
                    "max_ram_growth_mb": args.max_ram_growth_mb,
                    "max_gdi_growth": args.max_gdi_growth,
                },
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("passed") else 2
        elif args.cmd == "export-scenario":
            res = _post(args.port, "/export-scenario", {"session": sess, "name": args.name, "out_path": args.out})
        elif args.cmd == "batch":
            if args.steps_file:
                raw_b = json.loads(pathlib.Path(args.steps_file).read_text(encoding="utf-8-sig"))
                steps_list = raw_b["steps"] if isinstance(raw_b, dict) and "steps" in raw_b else raw_b
            elif args.steps_json:
                steps_list = json.loads(args.steps_json)
            else:
                raise ValueError("Informe --steps-json ou --file para wga batch.")
            res = _post(
                args.port,
                "/batch",
                {
                    "session": sess,
                    "steps": steps_list,
                    "fast": bool(args.fast),
                    "capture_last": not bool(args.no_capture_last),
                    "stop_on_error": not bool(args.continue_on_error),
                },
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("passed") else 2
        elif args.cmd == "crash":
            res = _post(args.port, "/crash", {"session": sess})
        elif args.cmd == "madexcept":
            res = _post(args.port, "/madexcept", {"session": sess})
        elif args.cmd == "query":
            res = _post(args.port, "/query", {"session": sess, "sql": args.sql})
        elif args.cmd == "stop":
            res = _post(args.port, "/stop", {"session": sess, "kill_attached": args.kill_attached, "shutdown_daemon": args.shutdown})
        else:
            raise ValueError(f"Comando desconhecido: {args.cmd}")

        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    finally:
        _ACTIVE_BASE_URL = prev_url
        _ACTIVE_AUTH_TOKEN = prev_tok


if __name__ == "__main__":
    raise SystemExit(main())
