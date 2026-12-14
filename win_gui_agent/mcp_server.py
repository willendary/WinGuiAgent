# -*- coding: utf-8 -*-
"""Zero-dependency stdio MCP server exposing all 37 multi-session WinGuiAgent v1.0 tools with lean delta mode."""
from __future__ import annotations

import base64
import io
import json
import os
import pathlib
import sys
import tempfile
import time
from typing import Any

from PIL import Image

from win_gui_agent import __version__
from win_gui_agent.compare_builds import compare_builds
from win_gui_agent.config import WinGuiSettings
from win_gui_agent.daemon import SessionManager
from win_gui_agent.errors import InvalidArgumentError, serialize_error
from win_gui_agent.logging_config import get_logger, log_context
from win_gui_agent.security import SecurityPolicy

_log = get_logger("mcp_server")
from win_gui_agent.vision import resize_for_ai_tokens

PROTOCOL_VERSION = "2024-11-05"

_SESS_PROP = {"type": "string", "default": "default", "description": "Optional named session ID for concurrent multi-app testing."}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "gui_start",
        "description": "Launch any Windows executable (sandboxes: none/tempdir/sqlite/config_backup/firebird_sky, isolated desktop, auto-wait, video GIF).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "exe_path": {"type": "string"},
                "args": {"type": "array", "items": {"type": "string"}},
                "cwd": {"type": "string"},
                "sandbox": {"type": "string", "enum": ["none", "tempdir", "sqlite", "config_backup", "firebird_sky"]},
                "sqlite_db": {"type": "string"},
                "config_files": {"type": "array", "items": {"type": "string"}},
                "config_reg_keys": {"type": "array", "items": {"type": "string"}},
                "source_fdb": {"type": "string"},
                "isolated_desktop": {"type": "boolean", "default": False},
                "record_video": {"type": "boolean", "default": False},
                "auto_wait_s": {"type": "number", "default": 0.0},
                "input_mode": {"type": "string", "enum": ["auto", "background", "uia", "foreground"]},
                "ocr_enrich": {"type": "boolean", "default": False},
                "prefer_gpu": {"type": "boolean", "default": False},
                "wait_s": {"type": "number", "default": 2.0},
                "grid": {"type": "boolean", "default": False},
                "include_image": {"type": "boolean", "default": True},
                "max_image_width": {"type": "integer", "default": 1280},
            },
            "required": ["exe_path"],
        },
    },
    {
        "name": "gui_attach",
        "description": "Attach to an already-running Windows app by PID, process_name, window_title, or window_cls (safe detach on stop; checks UIPI/UAC).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "pid": {"type": "integer"},
                "process_name": {"type": "string"},
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "input_mode": {"type": "string", "enum": ["auto", "background", "uia", "foreground"]},
                "auto_wait_s": {"type": "number", "default": 0.0},
                "include_image": {"type": "boolean", "default": True},
                "max_image_width": {"type": "integer", "default": 1280},
            },
        },
    },
    {
        "name": "gui_sessions",
        "description": "List all active named sessions with PID, sandbox, UIPI status, and latest RAM/GDI metrics.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "gui_diff_sessions",
        "description": "Visually diff the active windows of two concurrent named sessions side-by-side.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_a": {"type": "string", "default": "default"},
                "session_b": {"type": "string"},
                "max_diff_ratio": {"type": "number", "default": 0.01},
                "max_shift_px": {"type": "integer", "default": 1},
                "min_ssim": {"type": "number"},
                "include_image": {"type": "boolean", "default": True},
            },
            "required": ["session_b"],
        },
    },
    {
        "name": "gui_compare_builds",
        "description": "Run the same JSON visual scenario on old_exe vs new_exe and produce an A/B side-by-side HTML/JSON regression report.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "old_exe": {"type": "string"},
                "new_exe": {"type": "string"},
                "scenario": {"type": "string"},
                "out_dir": {"type": "string"},
                "max_diff_ratio": {"type": "number", "default": 0.01},
                "max_shift_px": {"type": "integer", "default": 1},
                "min_ssim": {"type": "number", "default": 0.97},
                "junit_path": {"type": "string"},
            },
            "required": ["old_exe", "new_exe", "scenario"],
        },
    },
    {
        "name": "gui_windows",
        "description": "List visible windows for a session or across the whole desktop (all=true).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "all": {"type": "boolean", "default": False},
                "include_minimized": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "gui_inspect",
        "description": "Capture Set-of-Mark screenshot + compact refs (supports OCR-fused labeling, pixel grid, WGC/GPU capture, and token-lean delta mode).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "annotate": {"type": "boolean", "default": True},
                "grid": {"type": "boolean", "default": False},
                "grid_step": {"type": "integer", "default": 100},
                "ocr_enrich": {"type": "boolean", "default": False},
                "add_unmatched_ocr": {"type": "boolean", "default": False},
                "delta": {"type": "boolean", "default": True},
                "lean": {"type": "boolean", "default": True},
                "prefer_gpu": {"type": "boolean", "default": False},
                "include_image": {"type": "boolean", "default": True},
                "max_image_width": {"type": "integer", "default": 1280},
            },
        },
    },
    {
        "name": "gui_screenshot",
        "description": "Capture a clean PNG screenshot (with optional SoM, grid, or WGC/GPU backend).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "filename": {"type": "string"},
                "annotate": {"type": "boolean", "default": False},
                "grid": {"type": "boolean", "default": False},
                "prefer_gpu": {"type": "boolean", "default": False},
                "include_image": {"type": "boolean", "default": True},
                "max_image_width": {"type": "integer", "default": 1280},
            },
        },
    },
    {
        "name": "gui_crop",
        "description": "Magnifying-glass zoom/crop of a sub-region [x1,y1,x2,y2] or around an element ref (with optional OCR).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "ref": {"type": "integer"},
                "name": {"type": "string"},
                "rect": {"type": "array", "items": {"type": "integer"}},
                "pad": {"type": "integer", "default": 12},
                "zoom": {"type": "number", "default": 2.0},
                "run_ocr": {"type": "boolean", "default": False},
                "include_image": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "gui_lint",
        "description": "Run automated Visual Layout Linter (overlaps, out-of-bounds, text truncation, WCAG low contrast, misalignment).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "use_ocr": {"type": "boolean", "default": False},
                "check_contrast": {"type": "boolean", "default": True},
                "check_alignment": {"type": "boolean", "default": True},
                "include_image": {"type": "boolean", "default": True},
                "max_image_width": {"type": "integer", "default": 1280},
            },
        },
    },
    {
        "name": "gui_responsive_audit",
        "description": "Resize window across multiple viewports (e.g. [[800,600],[1024,768],[1366,768],'maximize']), lint each, and restore.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "viewports": {"type": "array"},
                "use_ocr": {"type": "boolean", "default": False},
                "restore_original": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "gui_a11y_audit",
        "description": "Run static accessibility checks (missing names, duplicate AutomationIds) + active keyboard Tab-order focus trap audit.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "max_tabs": {"type": "integer", "default": 25},
                "check_tab_order": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "gui_perf",
        "description": "Return RAM, Private MB, GDI/USER handles, CPU time, latency summary, leak warnings, and UAC/UIPI elevation status.",
        "inputSchema": {"type": "object", "properties": {"session": _SESS_PROP}},
    },
    {
        "name": "gui_approve_baseline",
        "description": "Approve/update a visual baseline PNG from a captured screenshot or live window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "baseline": {"type": "string"},
                "current": {"type": "string"},
            },
            "required": ["baseline"],
        },
    },
    {
        "name": "gui_click",
        "description": "Self-healing click with Auto-Wait (`timeout_s`) by ref, name, automation_id, ocr_text, template image, or (x, y).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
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
                "timeout_s": {"type": "number"},
                "self_heal": {"type": "boolean", "default": True},
                "wait_after": {"type": "number", "default": 0.6},
                "include_image": {"type": "boolean", "default": True},
                "max_image_width": {"type": "integer", "default": 1280},
            },
        },
    },
    {
        "name": "gui_hover",
        "description": "Move/hover mouse pointer over an element or relative (x, y).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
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
        "description": "Type text into a control with Auto-Wait (`timeout_s`) and optional `--secret` masking.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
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
                "timeout_s": {"type": "number"},
                "press_enter": {"type": "boolean", "default": False},
                "include_image": {"type": "boolean", "default": True},
                "max_image_width": {"type": "integer", "default": 1280},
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
                "session": _SESS_PROP,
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
        "description": "Scroll mouse wheel vertically or horizontally.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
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
        "description": "Drag between two relative points (x1,y1)->(x2,y2) or element refs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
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
                "session": _SESS_PROP,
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
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "action": {"type": "string", "enum": ["list", "invoke"], "default": "list"},
                "path": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_select_option",
        "description": "Select an option in a ComboBox or ListBox by text (with Auto-Wait).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "ref": {"type": "integer"},
                "name": {"type": "string"},
                "automation_id": {"type": "string"},
                "option": {"type": "string"},
                "timeout_s": {"type": "number"},
                "include_image": {"type": "boolean", "default": True},
            },
            "required": ["option"],
        },
    },
    {
        "name": "gui_set_checkbox",
        "description": "Idempotently check or uncheck a CheckBox control (with Auto-Wait).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "ref": {"type": "integer"},
                "name": {"type": "string"},
                "automation_id": {"type": "string"},
                "checked": {"type": "boolean", "default": True},
                "timeout_s": {"type": "number"},
                "include_image": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "gui_read_table",
        "description": "Read structured headers and rows from a DataGrid/Table/ListView (with OCR row-clustering fallback).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "ref": {"type": "integer"},
                "name": {"type": "string"},
                "use_ocr_fallback": {"type": "boolean", "default": True},
                "max_rows": {"type": "integer", "default": 100},
            },
        },
    },
    {
        "name": "gui_file_dialog",
        "description": "Fill and confirm a standard Windows #32770 Open/Save file dialog.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "file_path": {"type": "string"},
                "confirm_button": {"type": "string"},
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "gui_clipboard",
        "description": "Read (action='get') or write (action='set', text=...) Windows clipboard Unicode text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "action": {"type": "string", "enum": ["get", "set"], "default": "get"},
                "text": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_ocr",
        "description": "Extract text and word bounding boxes using fast persistent Windows WinRT OCR.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "query": {"type": "string"},
                "lang": {"type": "string", "default": "auto"},
            },
        },
    },
    {
        "name": "gui_find_image",
        "description": "Locate a template icon/image via exact FFT matching (supports multi-scale & RGBA alpha masks).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "template": {"type": "string"},
                "threshold": {"type": "number", "default": 0.85},
                "multi_scale": {"type": "boolean", "default": False},
                "max_matches": {"type": "integer", "default": 5},
            },
            "required": ["template"],
        },
    },
    {
        "name": "gui_diff",
        "description": "Perceptual & pixel visual diff vs baseline PNG (SSIM, anti-shift, dynamic auto-mask, 3-panel diff PNG).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "baseline": {"type": "string"},
                "max_diff_ratio": {"type": "number", "default": 0.01},
                "channel_tolerance": {"type": "integer", "default": 8},
                "max_shift_px": {"type": "integer", "default": 0},
                "min_ssim": {"type": "number"},
                "auto_mask_dynamic": {"type": "boolean", "default": False},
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
                "session": _SESS_PROP,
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
        "description": "Run visual/layout/responsive/a11y/perf/functional assertions (13 assertion kinds).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": _SESS_PROP,
                "kind": {"type": "string"},
                "window_cls": {"type": "string"},
                "window_title": {"type": "string"},
                "ref": {"type": "integer"},
                "name": {"type": "string"},
                "expected": {"type": "string"},
                "text": {"type": "string"},
                "use_ocr": {"type": "boolean", "default": False},
                "strict": {"type": "boolean", "default": False},
                "baseline": {"type": "string"},
                "update_baseline": {"type": "boolean", "default": False},
                "max_diff_ratio": {"type": "number", "default": 0.01},
                "max_shift_px": {"type": "integer", "default": 0},
                "min_ssim": {"type": "number"},
                "auto_mask_dynamic": {"type": "boolean", "default": False},
                "template": {"type": "string"},
                "threshold": {"type": "number", "default": 0.85},
                "multi_scale": {"type": "boolean", "default": False},
                "max_ram_mb": {"type": "number"},
                "max_gdi_handles": {"type": "integer"},
                "max_user_handles": {"type": "integer"},
                "max_ram_growth_mb": {"type": "number"},
                "max_gdi_growth": {"type": "integer"},
            },
            "required": ["kind"],
        },
    },
    {
        "name": "gui_crash_check",
        "description": "Inspect the active process for crashes, WER dialogs, error popups, or Delphi madExcept.",
        "inputSchema": {"type": "object", "properties": {"session": _SESS_PROP}},
    },
    {
        "name": "gui_query",
        "description": "Execute a SQL query against an active DB-backed sandbox (sqlite or firebird_sky).",
        "inputSchema": {
            "type": "object",
            "properties": {"session": _SESS_PROP, "sql": {"type": "string"}},
            "required": ["sql"],
        },
    },
    {
        "name": "gui_export_scenario",
        "description": "Export recorded steps from a session into a runnable declarative JSON test scenario.",
        "inputSchema": {
            "type": "object",
            "properties": {"session": _SESS_PROP, "name": {"type": "string"}, "out_path": {"type": "string"}},
        },
    },
    {
        "name": "gui_prune",
        "description": "Clean up stale orphaned gui_agent_* temp folders and registry keys.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_age_hours": {"type": "number", "default": 2.0},
                "roots": {"type": "array", "items": {"type": "string"}},
                "reg_base_keys": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "gui_stop",
        "description": "Stop (or detach from) a session, clean sandbox/desktop resources, save GIF & build replay.html.",
        "inputSchema": {
            "type": "object",
            "properties": {"session": _SESS_PROP, "kill_attached": {"type": "boolean", "default": False}},
        },
    },
]


def default_mcp_out_dir() -> pathlib.Path:
    settings = WinGuiSettings.load()
    if settings.out_dir:
        return pathlib.Path(settings.out_dir).resolve()
    return (
        pathlib.Path(settings.temp_root)
        / "mcp_sessions"
        / time.strftime("%Y%m%d_%H%M%S")
    ).resolve()


class McpServer:
    """JSON-RPC 2.0 multi-session MCP server backed by SessionManager."""

    def __init__(
        self,
        out_dir: str | pathlib.Path | None = None,
        policy: SecurityPolicy | None = None,
    ) -> None:
        settings = WinGuiSettings.load()
        resolved = pathlib.Path(out_dir).resolve() if out_dir else default_mcp_out_dir()
        eff_policy = policy or SecurityPolicy.from_mode(
            settings.security_mode,
            allowed_write_roots=settings.allowed_write_roots,
            allowed_executables=settings.allowed_executables,
            redact_passwords_in_images=settings.redact_passwords_in_images,
        )
        self.policy = eff_policy
        self.manager = SessionManager(
            base_out_dir=resolved,
            max_sessions=settings.max_sessions,
            policy=eff_policy,
        )
        self.controller = self.manager.get("default")  # backward-compatible attribute

    def _extract_preview_image(self, res: dict[str, Any]) -> pathlib.Path | None:
        for key in ("lint_png", "diff_png", "annotated_screenshot", "screenshot"):
            val = res.get(key)
            if val and pathlib.Path(val).is_file():
                return pathlib.Path(val)
        det = res.get("details")
        if isinstance(det, dict):
            for key in ("lint_png", "diff_png", "screenshot"):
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

    def _encode_image_for_mcp(self, img_path: pathlib.Path, max_w: int) -> tuple[str, float]:
        if max_w <= 0:
            return base64.b64encode(img_path.read_bytes()).decode("ascii"), 1.0
        with Image.open(img_path) as im:
            scaled, ratio = resize_for_ai_tokens(im.convert("RGB"), max_width=max_w)
            if ratio == 1.0:
                return base64.b64encode(img_path.read_bytes()).decode("ascii"), 1.0
            buf = io.BytesIO()
            scaled.save(buf, format="PNG", optimize=True)
            return base64.b64encode(buf.getvalue()).decode("ascii"), ratio

    def _strip_verbose_elements(self, res: dict[str, Any]) -> dict[str, Any]:
        state = res.get("state") if isinstance(res.get("state"), dict) else res
        wins = state.get("windows") if isinstance(state, dict) else None
        if isinstance(wins, list):
            for w in wins:
                if "elements_compact" in w and "elements" in w:
                    del w["elements"]
        return res

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        include_img = bool(args.pop("include_image", True))
        max_img_w = int(args.pop("max_image_width", 1280))
        lean = bool(args.pop("lean", True))
        sess_name = args.pop("session", "default")

        if name == "gui_sessions":
            res = self.manager.list_sessions()
        elif name == "gui_diff_sessions":
            res = self.manager.diff_sessions(args)
        elif name == "gui_prune":
            res = self.manager.prune(args)
        elif name == "gui_compare_builds":
            self.policy.check_action("compare_builds", args)
            res = compare_builds(
                old_exe=str(args["old_exe"]),
                new_exe=str(args["new_exe"]),
                scenario=str(args["scenario"]),
                out_dir=args.get("out_dir") or (self.manager.base_out_dir / f"ab_{int(time.time())}"),
                max_diff_ratio=float(args.get("max_diff_ratio", 0.01)),
                max_shift_px=int(args.get("max_shift_px", 1)),
                min_ssim=float(args.get("min_ssim", 0.97)),
                junit_path=args.get("junit_path"),
            )
        else:
            ctrl = self.manager.get(sess_name)
            handlers = {
                "gui_start": ctrl.start,
                "gui_attach": ctrl.attach,
                "gui_windows": ctrl.list_windows,
                "gui_inspect": ctrl.inspect,
                "gui_screenshot": ctrl.screenshot,
                "gui_crop": ctrl.crop,
                "gui_lint": ctrl.lint,
                "gui_responsive_audit": ctrl.responsive_audit,
                "gui_a11y_audit": ctrl.a11y_audit,
                "gui_perf": ctrl.perf_summary,
                "gui_approve_baseline": ctrl.approve_baseline,
                "gui_click": ctrl.click,
                "gui_hover": ctrl.hover,
                "gui_type": ctrl.type_text,
                "gui_key": ctrl.key,
                "gui_scroll": ctrl.scroll,
                "gui_drag": ctrl.drag,
                "gui_window": ctrl.window,
                "gui_menu": ctrl.menu,
                "gui_select_option": ctrl.select_option,
                "gui_set_checkbox": ctrl.set_checkbox,
                "gui_read_table": ctrl.read_table,
                "gui_file_dialog": ctrl.file_dialog,
                "gui_clipboard": ctrl.clipboard,
                "gui_ocr": ctrl.ocr,
                "gui_find_image": ctrl.find_image,
                "gui_diff": ctrl.diff,
                "gui_wait": ctrl.wait,
                "gui_assert": ctrl.assert_state,
                "gui_query": ctrl.query,
                "gui_export_scenario": ctrl.export_scenario,
                "gui_stop": ctrl.stop,
            }
            if name == "gui_crash_check":
                res = ctrl.crash_check()
            elif name in handlers:
                if name == "gui_inspect":
                    args.setdefault("include_raw_trees", False)
                    args.setdefault("delta", True)
                    if lean:
                        args.setdefault("compact_only", True)
                res = handlers[name](args)
                if lean and name in ("gui_start", "gui_attach", "gui_click", "gui_type", "gui_key", "gui_window", "gui_menu"):
                    res = self._strip_verbose_elements(res)
            else:
                raise InvalidArgumentError(f"Unknown MCP tool: {name}", details={"tool": name})

        img_block = None
        if include_img:
            img_path = self._extract_preview_image(res)
            if img_path is not None:
                b64, scale = self._encode_image_for_mcp(img_path, max_w=max_img_w)
                if scale < 1.0:
                    res["mcp_image_scale"] = scale
                img_block = {"type": "image", "data": b64, "mimeType": "image/png"}

        content: list[dict[str, Any]] = [
            {"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}
        ]
        if img_block is not None:
            content.append(img_block)
        return {"content": content, "isError": False}

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method", "")
        req_id = req.get("id")
        params = req.get("params") or {}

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
            _, err_payload = serialize_error(exc)
            if method == "tools/call":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(err_payload, ensure_ascii=False),
                            }
                        ],
                        "isError": True,
                    },
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": err_payload["error"], "data": err_payload},
            }

    def shutdown(self) -> None:
        self.manager.cleanup_all(close_workers=True)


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
