# -*- coding: utf-8 -*-
"""Zero-dependency stdio MCP (Model Context Protocol) server exposing WinGuiAgent tools to AI agents."""
from __future__ import annotations

import base64
import json
import os
import pathlib
import sys
import tempfile
import time
from typing import Any

from win_gui_agent import __version__
from win_gui_agent.daemon import GuiSessionController

PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "gui_start",
        "description": "Launch any Windows executable for visual testing (supports optional tempdir or firebird_sky sandbox).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "exe_path": {"type": "string", "description": "Path or executable name on PATH (e.g. notepad.exe, D:\\app\\MyApp.exe)."},
                "args": {"type": "array", "items": {"type": "string"}},
                "cwd": {"type": "string"},
                "sandbox": {"type": "string", "enum": ["none", "tempdir", "firebird_sky"]},
                "source_fdb": {"type": "string", "description": "Optional Firebird .fdb path (auto-enables firebird_sky sandbox)."},
                "input_mode": {"type": "string", "enum": ["auto", "background", "uia", "foreground"]},
                "wait_s": {"type": "number", "default": 2.0},
                "grid": {"type": "boolean", "default": False},
                "include_image": {"type": "boolean", "default": True},
            },
            "required": ["exe_path"],
        },
    },
    {
        "name": "gui_attach",
        "description": "Attach to an already-running Windows app by PID, process_name, window_title, or window_cls (safe detach on stop).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pid": {"type": "integer"},
                "process_name": {"type": "string"},
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "input_mode": {"type": "string", "enum": ["auto", "background", "uia", "foreground"]},
                "include_image": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "gui_windows",
        "description": "List visible windows for the active session or across the whole desktop (all=true).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "all": {"type": "boolean", "default": False},
                "include_minimized": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "gui_inspect",
        "description": "Capture screenshot + Set-of-Mark numbered overlay and list unified Win32/UIA elements with refs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "annotate": {"type": "boolean", "default": True},
                "grid": {"type": "boolean", "default": False},
                "grid_step": {"type": "integer", "default": 100},
                "include_raw_trees": {"type": "boolean", "default": False},
                "include_image": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "gui_screenshot",
        "description": "Capture a clean PNG screenshot (with optional Set-of-Mark or pixel grid overlay) of a target window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "filename": {"type": "string"},
                "annotate": {"type": "boolean", "default": False},
                "grid": {"type": "boolean", "default": False},
                "grid_step": {"type": "integer", "default": 100},
                "include_image": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "gui_click",
        "description": "Click an element by Set-of-Mark ref, name, automation_id, ocr_text, template image, or relative (x, y).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "ref": {"type": "integer"},
                "name": {"type": "string"},
                "automation_id": {"type": "string"},
                "control_type": {"type": "string"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "ocr_text": {"type": "string"},
                "image": {"type": "string"},
                "double": {"type": "boolean", "default": False},
                "right": {"type": "boolean", "default": False},
                "middle": {"type": "boolean", "default": False},
                "input_mode": {"type": "string", "enum": ["auto", "background", "uia", "foreground"]},
                "wait_after": {"type": "number", "default": 0.6},
                "include_image": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "gui_hover",
        "description": "Move/hover mouse pointer over an element (ref/name/automation_id) or relative (x, y).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "ref": {"type": "integer"},
                "name": {"type": "string"},
                "automation_id": {"type": "string"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "include_image": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "gui_type",
        "description": "Type text into a control identified by ref, name, automation_id, control_type, or (x, y).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "ref": {"type": "integer"},
                "name": {"type": "string"},
                "automation_id": {"type": "string"},
                "control_type": {"type": "string"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "text": {"type": "string"},
                "secret": {"type": "boolean", "default": False},
                "clear": {"type": "boolean", "default": True},
                "mode": {"type": "string", "enum": ["auto", "char", "settext", "uia", "sendinput"], "default": "auto"},
                "press_enter": {"type": "boolean", "default": False},
                "include_image": {"type": "boolean", "default": True},
            },
            "required": ["text"],
        },
    },
    {
        "name": "gui_key",
        "description": "Send a key or chord (e.g. ENTER, TAB, ESC, CTRL+S, CTRL+C, ALT+F4, SHIFT+TAB).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "ref": {"type": "integer"},
                "key": {"type": "string"},
                "input_mode": {"type": "string", "enum": ["auto", "background", "uia", "foreground"]},
                "include_image": {"type": "boolean", "default": True},
            },
            "required": ["key"],
        },
    },
    {
        "name": "gui_scroll",
        "description": "Scroll mouse wheel vertically or horizontally on a window or element.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "delta": {"type": "integer", "default": -3},
                "horizontal": {"type": "boolean", "default": False},
                "ref": {"type": "integer"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
            },
        },
    },
    {
        "name": "gui_drag",
        "description": "Drag between two relative points (x1,y1)->(x2,y2) or element refs (from_ref->to_ref).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "from_ref": {"type": "integer"},
                "to_ref": {"type": "integer"},
                "x1": {"type": "integer"},
                "y1": {"type": "integer"},
                "x2": {"type": "integer"},
                "y2": {"type": "integer"},
            },
        },
    },
    {
        "name": "gui_window",
        "description": "Resize, move, maximize, minimize, restore, focus, or close a target window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "action": {"type": "string", "enum": ["move", "resize", "bounds", "maximize", "minimize", "restore", "focus", "close"]},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "w": {"type": "integer"},
                "h": {"type": "integer"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "gui_menu",
        "description": "List or invoke menu items (MainMenu, #32768 popup, or UIA MenuBar).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "action": {"type": "string", "enum": ["list", "invoke"], "default": "list"},
                "path": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_ocr",
        "description": "Extract text and word bounding boxes from the current window using native Windows OCR.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "query": {"type": "string"},
                "lang": {"type": "string", "default": "auto"},
            },
        },
    },
    {
        "name": "gui_find_image",
        "description": "Locate a template icon/image inside the target window via exact FFT template matching.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "template": {"type": "string"},
                "threshold": {"type": "number", "default": 0.85},
                "max_matches": {"type": "integer", "default": 5},
            },
            "required": ["template"],
        },
    },
    {
        "name": "gui_diff",
        "description": "Compare current window visually against a baseline PNG and generate a 3-panel diff image.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "baseline": {"type": "string"},
                "max_diff_ratio": {"type": "number", "default": 0.01},
                "channel_tolerance": {"type": "integer", "default": 8},
                "ignore_rects": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
                "include_image": {"type": "boolean", "default": True},
            },
            "required": ["baseline"],
        },
    },
    {
        "name": "gui_wait",
        "description": "Wait for a window to appear/disappear, control/text to appear, or UI to become visually stable/changed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "gone": {"type": "boolean", "default": False},
                "stable": {"type": "boolean", "default": False},
                "change": {"type": "boolean", "default": False},
                "control_name": {"type": "string"},
                "text": {"type": "string"},
                "timeout_s": {"type": "number", "default": 20.0},
            },
        },
    },
    {
        "name": "gui_assert",
        "description": "Run a visual or functional assertion (window_exists, window_gone, control_exists, control_text, control_enabled, text_visible, visual_match, template_match, no_crash).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string"},
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "ref": {"type": "integer"},
                "name": {"type": "string"},
                "expected": {"type": "string"},
                "text": {"type": "string"},
                "use_ocr": {"type": "boolean", "default": False},
                "baseline": {"type": "string"},
                "update_baseline": {"type": "boolean", "default": False},
                "max_diff_ratio": {"type": "number", "default": 0.01},
                "template": {"type": "string"},
                "threshold": {"type": "number", "default": 0.85},
            },
            "required": ["kind"],
        },
    },
    {
        "name": "gui_crash_check",
        "description": "Inspect the active process for crashes, WER dialogs, error popups, or Delphi madExcept.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "gui_query",
        "description": "Execute a SQL query against an active DB-backed sandbox (e.g. firebird_sky disposable copy).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string"},
            },
            "required": ["sql"],
        },
    },
    {
        "name": "gui_stop",
        "description": "Stop (or detach from) the target application, clean sandbox resources, and generate replay.html.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kill_attached": {"type": "boolean", "default": False},
            },
        },
    },
]


def default_mcp_out_dir() -> pathlib.Path:
    env_dir = os.environ.get("WINGUI_OUT_DIR", "").strip()
    if env_dir:
        return pathlib.Path(env_dir).resolve()
    return (
        pathlib.Path(tempfile.gettempdir())
        / "win_gui_agent"
        / "mcp_sessions"
        / time.strftime("%Y%m%d_%H%M%S")
    ).resolve()


class McpServer:
    """JSON-RPC 2.0 MCP server backed by a GuiSessionController."""

    def __init__(self, out_dir: str | pathlib.Path | None = None) -> None:
        resolved = pathlib.Path(out_dir).resolve() if out_dir else default_mcp_out_dir()
        self.controller = GuiSessionController(out_dir=resolved)

    def _extract_preview_image(self, res: dict[str, Any]) -> pathlib.Path | None:
        # Prefer diff_png -> annotated_screenshot -> raw screenshot
        for key in ("diff_png", "annotated_screenshot", "screenshot"):
            val = res.get(key)
            if val and pathlib.Path(val).is_file():
                return pathlib.Path(val)
        det = res.get("details")
        if isinstance(det, dict):
            for key in ("diff_png", "screenshot"):
                val = det.get(key)
                if val and pathlib.Path(val).is_file():
                    return pathlib.Path(val)
        state = res.get("state") if isinstance(res.get("state"), dict) else res
        wins = state.get("windows") if isinstance(state, dict) else None
        if isinstance(wins, list) and wins:
            for key in ("annotated_screenshot", "screenshot"):
                val = wins[0].get(key)
                if val and pathlib.Path(val).is_file():
                    return pathlib.Path(val)
        return None

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        include_img = bool(args.pop("include_image", True))
        handlers = {
            "gui_start": self.controller.start,
            "gui_attach": self.controller.attach,
            "gui_windows": self.controller.list_windows,
            "gui_inspect": self.controller.inspect,
            "gui_screenshot": self.controller.screenshot,
            "gui_click": self.controller.click,
            "gui_hover": self.controller.hover,
            "gui_type": self.controller.type_text,
            "gui_key": self.controller.key,
            "gui_scroll": self.controller.scroll,
            "gui_drag": self.controller.drag,
            "gui_window": self.controller.window,
            "gui_menu": self.controller.menu,
            "gui_ocr": self.controller.ocr,
            "gui_find_image": self.controller.find_image,
            "gui_diff": self.controller.diff,
            "gui_wait": self.controller.wait,
            "gui_assert": self.controller.assert_state,
            "gui_query": self.controller.query,
            "gui_stop": self.controller.stop,
        }
        if name == "gui_crash_check":
            res = self.controller.crash_check()
        elif name in handlers:
            if name == "gui_inspect" and "include_raw_trees" not in args:
                args["include_raw_trees"] = False
            res = handlers[name](args)
        else:
            raise ValueError(f"Unknown MCP tool: {name}")

        content: list[dict[str, Any]] = [
            {"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}
        ]
        if include_img:
            img_path = self._extract_preview_image(res)
            if img_path is not None:
                b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
                content.append({"type": "image", "data": b64, "mimeType": "image/png"})
        return {"content": content, "isError": False}

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method", "")
        req_id = req.get("id")
        params = req.get("params") or {}

        # Notifications have no id -> no response
        if req_id is None and method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                result: Any = {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "win-gui-agent", "version": __version__},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "resources/list":
                result = {"resources": []}
            elif method == "prompts/list":
                result = {"prompts": []}
            elif method == "tools/call":
                tname = str(params.get("name", ""))
                targs = dict(params.get("arguments") or {})
                result = self._call_tool(tname, targs)
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:  # noqa: BLE001
            if method == "tools/call":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps({"error": str(exc), "error_type": type(exc).__name__}, ensure_ascii=False),
                            }
                        ],
                        "isError": True,
                    },
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }

    def shutdown(self) -> None:
        self.controller._cleanup_sync()


def run_mcp_stdio(out_dir: str | pathlib.Path | None = None) -> None:
    """Serve MCP JSON-RPC 2.0 line-delimited UTF-8 messages over stdin/stdout."""
    try:
        if hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    server = McpServer(out_dir=out_dir)
    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
                sys.stdout.write(json.dumps(err) + "\n")
                sys.stdout.flush()
                continue
            resp = server.handle_request(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    finally:
        server.shutdown()


def main() -> int:
    out_dir = sys.argv[1] if len(sys.argv) > 1 else None
    run_mcp_stdio(out_dir=out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
