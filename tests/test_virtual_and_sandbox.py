# -*- coding: utf-8 -*-
"""Comprehensive tests for Issue #38:
- Strict no_steal focus/cursor protection (primary desktop vs IsolatedDesktop)
- Continuous MJPEG streaming (/stream.mjpeg) & upgraded /viewer compact PiP UI
- Embedded auto Live Viewer & wga://viewer resource inside McpServer
- Non-stealing Picture-in-Picture launcher (live_pip)
- Windows Sandbox (.wsb) XML/bootstrap generator, ready.json handshake & doctor check
- RemoteSessionController transparent authenticated HTTP proxy & host live-stream relay
- CLI commands: wga preview, wga sandbox-launch --dry-run, and --url/--auth-token
"""
from __future__ import annotations

import io
import json
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

from win_gui_agent.client import _resolve_daemon_url, build_parser, main as cli_main
from win_gui_agent.config import AppProfile, WinGuiSettings
from win_gui_agent.daemon import GuiSessionController, SessionManager
from win_gui_agent.doctor import run_doctor
from win_gui_agent.errors import PolicyDeniedError
from win_gui_agent.grounding import _propagate_password_masks
from win_gui_agent.http_server import create_http_server
from win_gui_agent.live_pip import build_viewer_urls, map_tk_key_event, open_live_preview
from win_gui_agent.mcp_server import McpServer
from win_gui_agent.sandboxes import WindowsSandboxProvider, create_sandbox
from win_gui_agent.viewer import LIVE_HTML
from win_gui_agent.win32_backend import (
    WM_CHAR,
    WM_KEYDOWN,
    WM_SETFOCUS,
    click_at_screen,
    drag_between_screen,
    focus_window_control,
    hover_at_screen,
    scroll_at_screen,
    send_key,
    type_into,
)
from win_gui_agent.win32_menus import manage_window


class VirtualExecutionAndSandboxTests(unittest.TestCase):
    def test_no_steal_blocks_foreground_and_skips_setfocus_on_primary_desktop(self) -> None:
        with self.assertRaises(PolicyDeniedError):
            click_at_screen(1234, 10, 10, input_mode="foreground", no_steal=True)
        with self.assertRaises(PolicyDeniedError):
            hover_at_screen(1234, 10, 10, input_mode="foreground", no_steal=True)
        with self.assertRaises(PolicyDeniedError):
            drag_between_screen(1234, 10, 10, 20, 20, input_mode="foreground", no_steal=True)
        with self.assertRaises(PolicyDeniedError):
            scroll_at_screen(1234, -3, 10, 10, input_mode="foreground", no_steal=True)
        with self.assertRaises(PolicyDeniedError):
            send_key(1234, "ENTER", input_mode="foreground", no_steal=True)
        with self.assertRaises(PolicyDeniedError):
            type_into(1234, "abc", mode="sendinput", no_steal=True)

        with patch("win_gui_agent.win32_backend.get_rect", return_value=(0, 0, 400, 300)):
            with patch("win_gui_agent.win32_backend.is_on_isolated_desktop", return_value=False):
                with self.assertRaises(PolicyDeniedError):
                    manage_window(1234, "focus", no_steal=True)

        # On primary desktop with no_steal=True, focus_window_control must ONLY PostMessageW(WM_SETFOCUS)
        with patch("win_gui_agent.win32_backend.is_on_isolated_desktop", return_value=False):
            with patch("win_gui_agent.win32_backend.u32.AttachThreadInput") as m_attach:
                with patch("win_gui_agent.win32_backend.u32.SetFocus") as m_sf:
                    with patch("win_gui_agent.win32_backend.u32.PostMessageW") as m_post:
                        focus_window_control(5555, no_steal=True)
                        m_attach.assert_not_called()
                        m_sf.assert_not_called()
                        m_post.assert_called_once_with(5555, WM_SETFOCUS, 0, 0)

        # Inside an IsolatedDesktop, SetFocus IS allowed even with no_steal=True (cannot affect primary desktop)
        with patch("win_gui_agent.win32_backend.is_on_isolated_desktop", return_value=True):
            with patch("win_gui_agent.win32_backend.u32.GetWindowThreadProcessId", return_value=0):
                with patch("win_gui_agent.win32_backend.u32.SetFocus") as m_sf:
                    with patch("win_gui_agent.win32_backend.u32.PostMessageW") as m_post:
                        focus_window_control(5555, no_steal=True)
                        m_sf.assert_called_once_with(5555)
                        m_post.assert_called_once_with(5555, WM_SETFOCUS, 0, 0)

    def test_settings_parse_virtual_execution_env_vars(self) -> None:
        s = WinGuiSettings.load(
            env={
                "WINGUI_NO_STEAL": "false",
                "WINGUI_ISOLATED_DESKTOP": "true",
                "WINGUI_LIVE_PREVIEW": "1",
                "WINGUI_LIVE_PREVIEW_OPEN": "pip",
                "WINGUI_LIVE_FPS": "6.5",
                "WINGUI_DAEMON_URL": "http://10.0.0.5:18765/",
            }
        )
        self.assertFalse(s.no_steal)
        self.assertTrue(s.isolated_desktop)
        self.assertTrue(s.live_preview)
        self.assertEqual(s.live_preview_open, "pip")
        self.assertAlmostEqual(s.live_fps, 6.5)
        self.assertEqual(s.daemon_url, "http://10.0.0.5:18765")

    def test_http_viewer_alias_and_mjpeg_stream(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mgr = SessionManager(td)
            srv = create_http_server(mgr, host="127.0.0.1", port=0, auth_token="stream-secret")
            port = int(srv.server_address[1])
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/viewer", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    body = resp.read().decode("utf-8")
                    self.assertIn("Stream MJPEG", body)
                    self.assertIn("SANDBOX REMOTO", body)
                    self.assertIn("VIRTUAL", body)

                # Unauthenticated /stream.mjpeg must fail 401
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/stream.mjpeg?max_frames=1", timeout=5)
                self.assertEqual(ctx.exception.code, 401)

                # Authenticated /stream.mjpeg returns 2 valid JPEG frames
                url = f"http://127.0.0.1:{port}/stream.mjpeg?max_frames=2&fps=15&token=stream-secret"
                with urllib.request.urlopen(url, timeout=8) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn("multipart/x-mixed-replace", resp.headers.get("Content-Type", ""))
                    raw = resp.read()
                    self.assertEqual(raw.count(b"--wgaframe\r\n"), 2)
                    self.assertIn(b"\xff\xd8", raw)  # JPEG SOI marker
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=3)
                mgr.cleanup_all(close_workers=True)

    def test_pip_key_mapping_backspace_arrows_chords_and_accents(self) -> None:
        self.assertEqual(map_tk_key_event("BackSpace", "\x08", 0), ("key", "BACK"))
        self.assertEqual(map_tk_key_event("Delete", "", 0), ("key", "DELETE"))
        self.assertEqual(map_tk_key_event("Return", "\r", 0), ("key", "ENTER"))
        self.assertEqual(map_tk_key_event("Tab", "\t", 0), ("key", "TAB"))
        self.assertEqual(map_tk_key_event("Tab", "", 0x0001), ("key", "SHIFT+TAB"))
        self.assertEqual(map_tk_key_event("Escape", "\x1b", 0), ("key", "ESC"))
        self.assertEqual(map_tk_key_event("Left", "", 0), ("key", "LEFT"))
        self.assertEqual(map_tk_key_event("F5", "", 0), ("key", "F5"))
        self.assertEqual(map_tk_key_event("space", " ", 0), ("char", " "))
        self.assertEqual(map_tk_key_event("a", "\x01", 0x0004), ("key", "CTRL+A"))
        self.assertEqual(map_tk_key_event("v", "\x16", 0x0004), ("key", "CTRL+V"))
        self.assertEqual(map_tk_key_event("z", "\x1a", 0x0004), ("key", "CTRL+Z"))
        self.assertEqual(map_tk_key_event("F4", "", 0x20000), ("key", "ALT+F4"))
        self.assertEqual(map_tk_key_event("ccedilla", "ç", 0), ("char", "ç"))
        self.assertEqual(map_tk_key_event("at", "@", 0), ("char", "@"))
        self.assertIsNone(map_tk_key_event("Shift_L", "", 0))
        self.assertIsNone(map_tk_key_event("Control_L", "", 0))

    def test_backspace_wm_char_and_click_first_false_and_viewer_controls(self) -> None:
        # Native DevExpress/Win32 Edit must receive WM_CHAR(0x08) on BACK
        with patch("win_gui_agent.win32_backend.get_class_name", return_value="TcxCustomInnerTextEdit"):
            with patch("win_gui_agent.win32_backend.focus_window_control"):
                with patch("win_gui_agent.win32_backend.u32.PostMessageW") as m_post:
                    send_key(777, "BACK", input_mode="background")
                    msgs = [(c.args[1], c.args[2]) for c in m_post.call_args_list]
                    self.assertIn((WM_KEYDOWN, 0x08), msgs)
                    self.assertIn((WM_CHAR, 0x08), msgs)

        # TkChild must NOT receive raw WM_CHAR(0x08) (which would insert '\x08')
        with patch("win_gui_agent.win32_backend.get_class_name", return_value="TkChild"):
            with patch("win_gui_agent.win32_backend.focus_window_control"):
                with patch("win_gui_agent.win32_backend.u32.PostMessageW") as m_post:
                    send_key(778, "BACK", input_mode="background")
                    msgs = [(c.args[1], c.args[2]) for c in m_post.call_args_list]
                    self.assertIn((WM_KEYDOWN, 0x08), msgs)
                    self.assertNotIn((WM_CHAR, 0x08), msgs)

        # click_first=False must skip _post_mouse_click so text caret stays in exact position
        with patch("win_gui_agent.win32_backend.get_rect", return_value=(0, 0, 200, 30)):
            with patch("win_gui_agent.win32_backend.get_class_name", return_value="Edit"):
                with patch("win_gui_agent.win32_backend.focus_window_control"):
                    with patch("win_gui_agent.win32_backend._post_mouse_click") as m_clk:
                        with patch("win_gui_agent.win32_backend.u32.PostMessageW") as m_post:
                            type_into(779, "Z", clear=False, mode="char", click_first=False)
                            m_clk.assert_not_called()
                            self.assertTrue(any(c.args[1] == WM_CHAR and c.args[2] == ord("Z") for c in m_post.call_args_list))

        # Web viewer exposes direct keyboard capture, Backspace, wheel, right-click & secret toggle
        for token in ("WEB_KEY_MAP", "Backspace", "chkSecret", "click_first: false", "contextmenu", "wheel"):
            self.assertIn(token, LIVE_HTML)

    def test_mcp_embedded_live_viewer_and_resource_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            srv = McpServer(out_dir=td)
            try:
                rlist = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "resources/list", "params": {}})
                assert rlist is not None
                uris = {r["uri"] for r in rlist["result"]["resources"]}
                self.assertIn("wga://viewer", uris)

                r0 = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "resources/read", "params": {"uri": "wga://viewer"}})
                assert r0 is not None
                v0 = json.loads(r0["result"]["contents"][0]["text"])
                self.assertFalse(v0["running"])

                info = srv.ensure_live_viewer(session="default", fps=6.0, open_mode="none")
                self.assertTrue(info["url"].startswith("http://127.0.0.1:"))
                self.assertIn("/viewer?", info["url"])
                self.assertIn("/stream.mjpeg?", info["stream_url"])

                # Embedded viewer must respond live on localhost
                with urllib.request.urlopen(info["url"], timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                with urllib.request.urlopen(info["stream_url"] + "&max_frames=1", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn(b"--wgaframe\r\n", resp.read())

                r1 = srv.handle_request({"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "wga://viewer"}})
                assert r1 is not None
                v1 = json.loads(r1["result"]["contents"][0]["text"])
                self.assertTrue(v1["running"])
                self.assertEqual(v1["base_url"], info["base_url"])
            finally:
                srv.shutdown()

    def test_live_pip_urls_and_open_modes(self) -> None:
        urls = build_viewer_urls("http://127.0.0.1:18765/", session="app v1", token="tok+1", fps=5)
        self.assertIn("session=app%20v1", urls["url"])
        self.assertIn("compact=1", urls["compact_url"])
        self.assertIn("token=tok%2B1", urls["stream_url"])

        none_res = open_live_preview("none", "http://127.0.0.1:18765")
        self.assertFalse(none_res["opened"])

        with patch("win_gui_agent.live_pip.webbrowser.open") as m_wb:
            b_res = open_live_preview("browser", "http://127.0.0.1:18765", session="s1")
            self.assertTrue(b_res["opened"])
            m_wb.assert_called_once()

        fake_proc = MagicMock(pid=42424)
        with patch("win_gui_agent.live_pip.subprocess.Popen", return_value=fake_proc) as m_pop:
            p_res = open_live_preview("pip", "http://127.0.0.1:18765", session="s1", token="secret")
            self.assertTrue(p_res["opened"])
            self.assertEqual(p_res["pip_pid"], 42424)
            self.assertIn("win_gui_agent.live_pip", m_pop.call_args.args[0])

    def test_windows_sandbox_wsb_xml_bootstrap_ready_handshake_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_exe = pathlib.Path(td) / "MyApp.exe"
            fake_exe.write_bytes(b"MZ")

            prof = AppProfile.from_dict(
                {
                    "exe_path": str(fake_exe),
                    "sandbox": "windows_sandbox",
                    "windows_sandbox": {
                        "memory_mb": 4096,
                        "vgpu": "Enable",
                        "port": 19001,
                        "temp_root": td,
                    },
                }
            )
            sb = create_sandbox(prof, session_id="testwsb")
            self.assertIsInstance(sb, WindowsSandboxProvider)
            assert isinstance(sb, WindowsSandboxProvider)

            info = sb.prepare(launch=False, wait_ready=False)
            self.assertFalse(info["launched"])
            self.assertTrue(sb.wsb_path.is_file())
            self.assertTrue(sb.bootstrap_path.is_file())

            # Validate XML well-formedness and security defaults
            root = ET.fromstring(sb.wsb_path.read_text(encoding="utf-8"))
            self.assertEqual(root.tag, "Configuration")
            self.assertEqual(root.findtext("VGpu"), "Enable")
            self.assertEqual(root.findtext("Networking"), "Enable")
            self.assertEqual(root.findtext("MemoryInMB"), "4096")
            self.assertEqual(root.findtext("ClipboardRedirection"), "Disable")
            self.assertEqual(root.findtext("AudioInput"), "Disable")
            self.assertIn("bootstrap.ps1", root.findtext("LogonCommand/Command") or "")
            mapped = [m.findtext("SandboxFolder") for m in root.findall("MappedFolders/MappedFolder")]
            self.assertTrue(any("wga_exchange" in (m or "") for m in mapped))
            self.assertTrue(any("wga_app" in (m or "") for m in mapped))
            self.assertTrue(sb.sandbox_exe_path.endswith("MyApp.exe"))

            ps1 = sb.bootstrap_path.read_text(encoding="utf-8")
            self.assertIn(sb.auth_token, ps1)
            self.assertIn("0.0.0.0", ps1)
            self.assertIn("19001", ps1)

            # Simulate in-sandbox ready.json handshake
            def _write_ready() -> None:
                time.sleep(0.15)
                sb.ready_path.write_text(
                    json.dumps(
                        {
                            "status": "ready",
                            "host": "172.25.10.2",
                            "port": 19001,
                            "remote_url": "http://172.25.10.2:19001",
                            "viewer_url": f"http://172.25.10.2:19001/viewer?token={sb.auth_token}",
                        }
                    ),
                    encoding="utf-8",
                )

            wt = threading.Thread(target=_write_ready, daemon=True)
            wt.start()
            ready = sb.wait_until_ready(timeout_s=5.0)
            wt.join(timeout=2)
            self.assertEqual(ready["status"], "ready")
            self.assertEqual(sb.remote_url, "http://172.25.10.2:19001")

            clean = sb.cleanup()
            self.assertFalse(clean["tmp_dir_exists"])

    def test_remote_session_controller_proxies_http_and_streams_through_host_viewer(self) -> None:
        with tempfile.TemporaryDirectory() as td_remote, tempfile.TemporaryDirectory() as td_host:
            # 1. Start simulated remote/Sandbox daemon with Bearer auth
            remote_mgr = SessionManager(td_remote)
            remote_srv = create_http_server(remote_mgr, host="127.0.0.1", port=0, auth_token="sandbox-tok")
            r_port = int(remote_srv.server_address[1])
            rt = threading.Thread(target=remote_srv.serve_forever, daemon=True)
            rt.start()

            # 2. Attach host McpServer session to the remote daemon
            mcp = McpServer(out_dir=td_host)
            try:
                remote_url = f"http://127.0.0.1:{r_port}"
                ctrl = mcp.manager.attach_remote_session("wsb1", remote_url, auth_token="sandbox-tok")
                h = ctrl.health()
                self.assertTrue(h["ok"])
                self.assertEqual(h["remote_url"], remote_url)

                # Proxy live_frame JPEG bytes from remote daemon
                jpg = ctrl.live_frame(max_w=640, som=False)
                self.assertTrue(jpg.startswith(b"\xff\xd8"))

                # Proxy MCP tools & resources transparently to the remote session
                r_health = mcp.handle_request(
                    {"jsonrpc": "2.0", "id": 10, "method": "resources/read", "params": {"uri": "wga://session/wsb1/health"}}
                )
                assert r_health is not None
                rh_body = json.loads(r_health["result"]["contents"][0]["text"])
                self.assertEqual(rh_body["remote_url"], remote_url)

                # Host embedded Live Viewer streams the remote Sandbox session cleanly!
                v_info = mcp.ensure_live_viewer(session="wsb1", fps=15, open_mode="none")
                with urllib.request.urlopen(v_info["stream_url"] + "&max_frames=1", timeout=6) as resp:
                    self.assertEqual(resp.status, 200)
                    raw = resp.read()
                    self.assertIn(b"--wgaframe\r\n", raw)
                    self.assertIn(b"\xff\xd8", raw)

                # Closing remote session cleans up cleanly
                stop_res = ctrl.stop()
                self.assertEqual(stop_res["remote_url"], remote_url)
            finally:
                mcp.shutdown()
                remote_srv.shutdown()
                remote_srv.server_close()
                rt.join(timeout=3)
                remote_mgr.cleanup_all(close_workers=True)

    def test_cli_virtual_commands_and_doctor_wsb_check(self) -> None:
        p = build_parser()
        ns1 = p.parse_args(["preview", "--url", "http://127.0.0.1:18765", "--fps", "6", "--browser"])
        self.assertEqual(ns1.cmd, "preview")
        self.assertTrue(ns1.browser)

        ns2 = p.parse_args(["start", "--exe", "notepad.exe", "--sandbox", "windows_sandbox", "--allow-steal"])
        self.assertEqual(ns2.sandbox, "windows_sandbox")
        self.assertTrue(ns2.allow_steal)

        self.assertEqual(_resolve_daemon_url(18765, "http://10.1.2.3:19999/"), "http://10.1.2.3:19999")
        with self.assertRaises(ValueError):
            _resolve_daemon_url(18765, "file:///etc/passwd")

        # sandbox-launch --dry-run produces valid JSON with wsb_path & auth_token
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["sandbox-launch", "--dry-run", "--exe", "notepad.exe"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertFalse(out["launched"])
        self.assertTrue(pathlib.Path(out["wsb_path"]).is_file())
        self.assertTrue(out["auth_token"])
        # Clean up generated dry-run dir
        import shutil

        shutil.rmtree(pathlib.Path(out["wsb_path"]).parent, ignore_errors=True)

        # wga doctor includes windows_sandbox check
        rep = run_doctor(check_winrt=False)
        names = {c["name"] for c in rep["checks"]}
        self.assertIn("windows_sandbox", names)

    def test_devexpress_parent_password_masking_propagates_and_scrubs_uia(self) -> None:
        merged = [
            {
                "ref": 1,
                "cls": "TcxTextEdit",
                "name": "MySecret123",
                "text": "MySecret123",
                "is_password": False,
                "rect": [120, 165, 361, 191],
            },
            {
                "ref": 2,
                "cls": "TcxCustomInnerTextEdit",
                "name": "***",
                "text": "***",
                "is_password": True,
                "rect": [123, 168, 359, 186],
            },
            {
                "ref": 3,
                "cls": "TcxComboBox",
                "name": "SKY",
                "text": "SKY",
                "is_password": False,
                "rect": [120, 124, 361, 150],
            },
        ]
        uia_lines = [
            "EditControl cls='TcxTextEdit' name='MySecret123' rect=(120,165,361,191)",
            "ComboBoxControl cls='TcxComboBox' name='SKY' rect=(120,124,361,150)",
        ]
        _propagate_password_masks(merged, [], uia_lines)
        self.assertTrue(merged[0]["is_password"])
        self.assertEqual(merged[0]["name"], "***")
        self.assertEqual(merged[0]["text"], "***")
        self.assertFalse(merged[2]["is_password"])
        self.assertEqual(merged[2]["name"], "SKY")
        self.assertNotIn("MySecret123", uia_lines[0])
        self.assertIn("***", uia_lines[0])

    def test_live_frame_nonblocking_while_sta_worker_is_busy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ctrl = GuiSessionController(td)
            try:
                cached = b"\xff\xd8CACHED_JPEG\xff\xd9"
                ctrl._last_frame_bytes = cached
                ctrl._last_frame_ts = 0.0  # force stale cache timestamp

                gate = threading.Event()
                entered = threading.Event()

                def _slow_sta() -> str:
                    entered.set()
                    gate.wait(timeout=3.0)
                    return "done"

                t = threading.Thread(target=lambda: ctrl.worker.submit(_slow_sta), daemon=True)
                t.start()
                self.assertTrue(entered.wait(timeout=2.0))

                # Must return cached frame IMMEDIATELY (0ms) instead of blocking behind _slow_sta!
                t0 = time.perf_counter()
                frame = ctrl.live_frame()
                elapsed = time.perf_counter() - t0
                self.assertEqual(frame, cached)
                self.assertLess(elapsed, 0.2)

                gate.set()
                t.join(timeout=3.0)
            finally:
                ctrl.close()

    def test_batch_endpoint_and_cli_parsing(self) -> None:
        p = build_parser()
        ns = p.parse_args(["batch", "--steps-json", '[{"action":"sleep","seconds":0.01}]', "--fast", "--no-capture-last"])
        self.assertEqual(ns.cmd, "batch")
        self.assertTrue(ns.fast)
        self.assertTrue(ns.no_capture_last)

        with tempfile.TemporaryDirectory() as td:
            mgr = SessionManager(td)
            srv = create_http_server(mgr, host="127.0.0.1", port=0)
            port = int(srv.server_address[1])
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/batch",
                    data=json.dumps(
                        {
                            "steps": [
                                {"action": "sleep", "seconds": 0.01},
                                {"action": "sleep", "seconds": 0.01},
                            ],
                            "capture_last": False,
                            "fast": True,
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    body = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(body["passed"])
                    self.assertEqual(body["steps_executed"], 2)
                    self.assertEqual(body["total_steps"], 2)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=3)
                mgr.cleanup_all(close_workers=True)

    def test_pip_key_mapping_backspace_arrows_chords_and_accents(self) -> None:
        self.assertEqual(map_tk_key_event("BackSpace", "\x08", 0), ("key", "BACK"))
        self.assertEqual(map_tk_key_event("Delete", "", 0), ("key", "DELETE"))
        self.assertEqual(map_tk_key_event("Return", "\r", 0), ("key", "ENTER"))
        self.assertEqual(map_tk_key_event("Tab", "\t", 0), ("key", "TAB"))
        self.assertEqual(map_tk_key_event("Tab", "", 0x0001), ("key", "SHIFT+TAB"))
        self.assertEqual(map_tk_key_event("Escape", "\x1b", 0), ("key", "ESC"))
        self.assertEqual(map_tk_key_event("Left", "", 0), ("key", "LEFT"))
        self.assertEqual(map_tk_key_event("F5", "", 0), ("key", "F5"))
        self.assertEqual(map_tk_key_event("space", " ", 0), ("char", " "))
        self.assertEqual(map_tk_key_event("a", "\x01", 0x0004), ("key", "CTRL+A"))
        self.assertEqual(map_tk_key_event("v", "\x16", 0x0004), ("key", "CTRL+V"))
        self.assertEqual(map_tk_key_event("z", "\x1a", 0x0004), ("key", "CTRL+Z"))
        self.assertEqual(map_tk_key_event("F4", "", 0x20000), ("key", "ALT+F4"))
        self.assertEqual(map_tk_key_event("ccedilla", "ç", 0), ("char", "ç"))
        self.assertEqual(map_tk_key_event("at", "@", 0), ("char", "@"))
        self.assertIsNone(map_tk_key_event("Shift_L", "", 0))
        self.assertIsNone(map_tk_key_event("Control_L", "", 0))

    def test_backspace_wm_char_and_click_first_false_and_viewer_controls(self) -> None:
        # Native DevExpress/Win32 Edit must receive WM_CHAR(0x08) on BACK
        with patch("win_gui_agent.win32_backend.get_class_name", return_value="TcxCustomInnerTextEdit"):
            with patch("win_gui_agent.win32_backend.focus_window_control"):
                with patch("win_gui_agent.win32_backend.u32.PostMessageW") as m_post:
                    send_key(777, "BACK", input_mode="background")
                    msgs = [(c.args[1], c.args[2]) for c in m_post.call_args_list]
                    self.assertIn((WM_KEYDOWN, 0x08), msgs)
                    self.assertIn((WM_CHAR, 0x08), msgs)

        # TkChild must NOT receive raw WM_CHAR(0x08) (which would insert '\x08')
        with patch("win_gui_agent.win32_backend.get_class_name", return_value="TkChild"):
            with patch("win_gui_agent.win32_backend.focus_window_control"):
                with patch("win_gui_agent.win32_backend.u32.PostMessageW") as m_post:
                    send_key(778, "BACK", input_mode="background")
                    msgs = [(c.args[1], c.args[2]) for c in m_post.call_args_list]
                    self.assertIn((WM_KEYDOWN, 0x08), msgs)
                    self.assertNotIn((WM_CHAR, 0x08), msgs)

        # click_first=False must skip _post_mouse_click so text caret stays in exact position
        with patch("win_gui_agent.win32_backend.get_rect", return_value=(0, 0, 200, 30)):
            with patch("win_gui_agent.win32_backend.get_class_name", return_value="Edit"):
                with patch("win_gui_agent.win32_backend.focus_window_control"):
                    with patch("win_gui_agent.win32_backend._post_mouse_click") as m_clk:
                        with patch("win_gui_agent.win32_backend.u32.PostMessageW") as m_post:
                            type_into(779, "Z", clear=False, mode="char", click_first=False)
                            m_clk.assert_not_called()
                            self.assertTrue(any(c.args[1] == WM_CHAR and c.args[2] == ord("Z") for c in m_post.call_args_list))

        # Web viewer exposes direct keyboard capture, Backspace, wheel, right-click & secret toggle
        for token in ("WEB_KEY_MAP", "Backspace", "chkSecret", "click_first: false", "contextmenu", "wheel"):
            self.assertIn(token, LIVE_HTML)


if __name__ == "__main__":
    unittest.main()
