# -*- coding: utf-8 -*-
"""Tests for Issue #2: security modes, destructive guardrails, visual password redaction, cross-process password focus, ISC_PASSWORD."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch

from PIL import Image

from win_gui_agent.config import FirebirdSkyConfig
from win_gui_agent.daemon import GuiSessionController
from win_gui_agent.errors import ErrorCode, PathNotAllowedError, PolicyDeniedError
from win_gui_agent.mcp_server import McpServer
from win_gui_agent.recorder import get_foreground_focused_hwnd, is_focused_password_control
from win_gui_agent.sandboxes.firebird_sky import FirebirdSkySandbox
from win_gui_agent.security import SecurityMode, SecurityPolicy, redact_command, redact_password_regions


class SecurityPolicyAndRedactionTests(unittest.TestCase):
    def test_read_only_mode_blocks_mutations_and_allows_observations(self) -> None:
        pol = SecurityPolicy.from_mode(SecurityMode.READ_ONLY)
        for ok_act in ("health", "windows", "inspect", "screenshot", "ocr", "diff", "lint", "perf", "crash", "attach"):
            pol.check_action(ok_act, {})
        for bad_act in ("start", "click", "type", "key", "menu", "window", "clipboard", "file_dialog", "query", "approve_baseline", "prune"):
            with self.assertRaises(PolicyDeniedError) as ctx:
                pol.check_action(bad_act, {})
            self.assertEqual(ctx.exception.code, ErrorCode.POLICY_DENIED)

        # MCP enforcement in read_only mode
        with tempfile.TemporaryDirectory() as td:
            srv = McpServer(out_dir=td, policy=pol)
            try:
                resp = srv.handle_request(
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "gui_click", "arguments": {"ref": 1}}}
                )
                assert resp is not None
                self.assertTrue(resp["result"]["isError"])
                body = json.loads(resp["result"]["content"][0]["text"])
                self.assertEqual(body["error_code"], str(ErrorCode.POLICY_DENIED))
            finally:
                srv.shutdown()

    def test_test_sandbox_mode_and_destructive_confirmation_gate(self) -> None:
        pol = SecurityPolicy.from_mode(SecurityMode.TEST_SANDBOX, allowed_executables=["notepad.exe"])
        # Non-whitelisted exe blocked
        with self.assertRaises(PolicyDeniedError):
            pol.check_action("start", {"exe_path": "cmd.exe", "sandbox": "tempdir"})
        # Whitelisted exe without sandbox blocked
        with self.assertRaises(PolicyDeniedError):
            pol.check_action("start", {"exe_path": "notepad.exe"})
        # Whitelisted exe with sandbox allowed
        pol.check_action("start", {"exe_path": "notepad.exe", "sandbox": "tempdir"})

        # Destructive button blocked without confirm=True
        with self.assertRaises(PolicyDeniedError):
            pol.check_action("click", {"name": "Excluir Cliente"})
        # Allowed with explicit confirm=True
        pol.check_action("click", {"name": "Excluir Cliente", "confirm": True})

    def test_path_containment_blocks_outside_writes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td) / "allowed"
            root.mkdir()
            pol = SecurityPolicy.from_mode("interactive", allowed_write_roots=[root])
            inside = pol.validate_write_path(root / "sub" / "base.png", default_root=root, enforce_containment=True)
            self.assertTrue(str(inside).startswith(str(root.resolve())))
            with self.assertRaises(PathNotAllowedError):
                pol.validate_write_path(pathlib.Path(td) / "escape.png", default_root=root, enforce_containment=True)

    def test_visual_password_redaction_and_command_scrubbing(self) -> None:
        img = Image.new("RGB", (200, 100), (255, 255, 255))
        els = [
            {"ref": 1, "is_password": False, "rel_rect": [10, 10, 80, 30]},
            {"ref": 2, "is_password": True, "rel_rect": [10, 40, 120, 70]},
        ]
        red = redact_password_regions(img, els)
        self.assertEqual(red.getpixel((20, 20)), (255, 255, 255))  # untouched
        self.assertEqual(red.getpixel((100, 55)), (15, 23, 42))    # redacted dark box

        cmd = ["app.exe", "--password", "supersecret", "--token=abc123", "--mode", "test"]
        self.assertEqual(redact_command(cmd), ["app.exe", "--password", "***", "--token=***", "--mode", "test"])

    def test_firebird_run_query_passes_password_via_env_not_cmdline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src_dir = pathlib.Path(td) / "src"
            sb_root = pathlib.Path(td) / "sb"
            src_dir.mkdir()
            sb_root.mkdir()
            src_fdb = src_dir / "dados.fdb"
            src_fdb.write_bytes(b"FAKEFDB")
            cfg = FirebirdSkyConfig(source_fdb=str(src_fdb), temp_root=str(sb_root), fb_password="secret_fb_pw")
            sb = FirebirdSkySandbox(cfg)
            sb.prepare()
            try:
                fake_proc = subprocess.CompletedProcess(args=[], returncode=0, stdout="OK", stderr="")
                with patch("win_gui_agent.sandboxes.firebird_sky.subprocess.run", return_value=fake_proc) as m_run:
                    sb.run_query("SELECT 1 FROM RDB$DATABASE")
                    called_cmd = m_run.call_args.args[0]
                    called_env = m_run.call_args.kwargs["env"]
                    self.assertNotIn("secret_fb_pw", " ".join(called_cmd))
                    self.assertNotIn("-password", called_cmd)
                    self.assertEqual(called_env["ISC_PASSWORD"], "secret_fb_pw")
            finally:
                sb.cleanup()

    def test_cross_process_focused_password_detection(self) -> None:
        code = textwrap.dedent(
            """
            import ctypes
            from ctypes import wintypes as wt
            u32 = ctypes.windll.user32
            k32 = ctypes.windll.kernel32
            WS_OVERLAPPEDWINDOW, WS_VISIBLE, WS_CHILD, ES_PASSWORD = 0x00CF0000, 0x10000000, 0x40000000, 0x0020
            WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
            class WC(ctypes.Structure):
                _fields_ = [("s", wt.UINT), ("p", WNDPROC), ("ce", ctypes.c_int), ("we", ctypes.c_int),
                            ("hi", wt.HINSTANCE), ("ic", wt.HANDLE), ("cu", wt.HANDLE), ("br", wt.HANDLE),
                            ("mn", wt.LPCWSTR), ("cn", wt.LPCWSTR)]
            u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            u32.DefWindowProcW.restype = ctypes.c_ssize_t
            u32.CreateWindowExW.restype = wt.HWND
            pw_box = [0]
            hi = k32.GetModuleHandleW(None)
            def wp(h, m, w, l):
                if m == 1:
                    pw_box[0] = u32.CreateWindowExW(0, "EDIT", "", WS_CHILD|WS_VISIBLE|ES_PASSWORD, 10, 10, 180, 26, h, 101, hi, None)
                    return 0
                if m == 2:
                    u32.PostQuitMessage(0)
                    return 0
                return u32.DefWindowProcW(h, m, w, l)
            pfn = WNDPROC(wp)
            wc = WC(0, pfn, 0, 0, hi, None, None, 6, None, "WgaPwFocusTest")
            u32.RegisterClassW(ctypes.byref(wc))
            hw = u32.CreateWindowExW(0, "WgaPwFocusTest", "PwFocusTest", WS_OVERLAPPEDWINDOW|WS_VISIBLE, 100, 100, 260, 120, None, None, hi, None)
            u32.ShowWindow(hw, 5)
            u32.SetForegroundWindow(hw)
            u32.SetFocus(pw_box[0])
            print(f"{hw} {pw_box[0]}", flush=True)
            msg = wt.MSG()
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
            """
        )
        proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            assert proc.stdout is not None
            hw_s, pw_s = proc.stdout.readline().strip().split()
            hw, pw = int(hw_s), int(pw_s)
            time.sleep(0.15)
            focused = get_foreground_focused_hwnd(hw)
            self.assertEqual(focused, pw)
            self.assertTrue(is_focused_password_control(hw))
        finally:
            proc.terminate()
            proc.wait(timeout=3)
            if proc.stdout:
                proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
