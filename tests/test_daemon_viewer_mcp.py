# -*- coding: utf-8 -*-
"""Tests for HTTP daemon, secret masking, XSS-safe viewer/replay, and MCP JSON-RPC server."""
from __future__ import annotations

import json
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest.mock import patch

from PIL import Image

from win_gui_agent.daemon import GuiSessionController, serve
from win_gui_agent.mcp_server import McpServer
from win_gui_agent.viewer import generate_replay_html


class DaemonViewerAndMcpTests(unittest.TestCase):
    def test_type_masks_secret_in_response_and_events(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ctrl = GuiSessionController(out_dir=td)
            ctrl.root_pid = 999999
            with (
                patch.object(ctrl, "_is_target_alive", return_value=True),
                patch.object(ctrl, "_select_target_window", return_value={"hwnd": 123, "cls": "TfmLogin", "title": "Login"}),
                patch("win_gui_agent.daemon.type_into_grounded_element", return_value={"target_hwnd": 456, "chars_sent": 7}),
            ):
                res = ctrl.type_text({"text": "segredo", "secret": True, "capture": False, "wait_after": 0})
                self.assertEqual(res["text_preview"], "***")
                self.assertNotIn("segredo", json.dumps(res))
                self.assertNotIn("segredo", json.dumps(ctrl.events))
            ctrl.root_pid = None

    def test_http_health_viewer_windows_and_shutdown(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            port = 18983
            t = threading.Thread(target=serve, kwargs={"port": port, "out_dir": td}, daemon=True)
            t.start()

            health = None
            for _ in range(25):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as resp:
                        health = json.loads(resp.read().decode("utf-8"))
                        break
                except Exception:  # noqa: BLE001
                    time.sleep(0.1)
            self.assertIsNotNone(health)
            self.assertTrue(health["ok"])

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as resp:
                html_body = resp.read().decode("utf-8")
            self.assertIn("WinGuiAgent", html_body)
            self.assertIn("Caixas SoM", html_body)
            self.assertIn("Aprovar Baseline", html_body)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/sessions", timeout=2) as resp:
                sess = json.loads(resp.read().decode("utf-8"))
            self.assertIn("default", sess["sessions"])

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/perf", timeout=2) as resp:
                perf = json.loads(resp.read().decode("utf-8"))
            self.assertIn("sample_count", perf)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/live.jpg?som=1", timeout=2) as resp:
                jpg_bytes = resp.read()
            self.assertTrue(jpg_bytes.startswith(b"\xff\xd8"))

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/windows?all=1", timeout=3) as resp:
                wins = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(wins["scope"], "desktop")

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/stop",
                data=json.dumps({"shutdown_daemon": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                stopped = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(stopped["shutdown"])
            self.assertTrue(pathlib.Path(stopped["replay_html"]).is_file())
            t.join(timeout=3)
            self.assertFalse(t.is_alive())

    def test_replay_html_escapes_script_tags_and_includes_som_and_diff(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = pathlib.Path(td)
            raw = out_dir / "001_App.png"
            som = out_dir / "001_App_som.png"
            diff = out_dir / "002_App_diff.png"
            for p in (raw, som, diff):
                Image.new("RGB", (64, 48), (20, 30, 40)).save(p)

            events = [
                {
                    "time": "10:00:00",
                    "action": "assert:visual_match",
                    "window_cls": "App",
                    "summary": "Check </script><img src=x onerror=alert(1)>",
                    "passed": True,
                    "screenshot": str(raw),
                    "annotated": str(som),
                    "diff_png": str(diff),
                }
            ]
            replay = generate_replay_html(out_dir, events)
            content = replay.read_text(encoding="utf-8")
            self.assertIn("001_App_som.png", content)
            self.assertIn("002_App_diff.png", content)
            self.assertNotIn("</script><img", content)
            self.assertIn("<\\/script>", content)

    def test_mcp_server_jsonrpc_handshake_and_tools(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            srv = McpServer(out_dir=td)
            try:
                init_resp = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                self.assertEqual(init_resp["result"]["serverInfo"]["name"], "win-gui-agent")

                notif_resp = srv.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"})
                self.assertIsNone(notif_resp)

                list_resp = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                tool_names = [t["name"] for t in list_resp["result"]["tools"]]
                self.assertIn("gui_start", tool_names)
                self.assertIn("gui_inspect", tool_names)
                self.assertIn("gui_diff", tool_names)
                self.assertIn("gui_assert", tool_names)

                call_resp = srv.handle_request(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "gui_windows", "arguments": {"all": True, "include_image": False}},
                    }
                )
                self.assertFalse(call_resp["result"]["isError"])
                payload = json.loads(call_resp["result"]["content"][0]["text"])
                self.assertEqual(payload["scope"], "desktop")

                bad_resp = srv.handle_request(
                    {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "unknown_tool", "arguments": {}}}
                )
                self.assertTrue(bad_resp["result"]["isError"])

                res_list = srv.handle_request({"jsonrpc": "2.0", "id": 5, "method": "resources/list", "params": {}})
                uris = {r["uri"] for r in res_list["result"]["resources"]}
                self.assertIn("wga://sessions", uris)
                self.assertIn("wga://policy", uris)
            finally:
                srv.shutdown()

    def test_mcp_stdio_subprocess_roundtrip_utf8(self) -> None:
        import subprocess
        import sys

        with tempfile.TemporaryDirectory() as td:
            msgs = [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "gui_windows", "arguments": {"all": True, "include_image": False}},
                    }
                ),
            ]
            proc = subprocess.run(
                [sys.executable, "-m", "win_gui_agent", "mcp", "--out-dir", td],
                input="\n".join(msgs) + "\n",
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=15,
                check=True,
            )
            lines = [json.loads(ln) for ln in proc.stdout.strip().splitlines() if ln.strip()]
            self.assertEqual(len(lines), 3)
            self.assertEqual(lines[0]["id"], 1)
            self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "win-gui-agent")
            self.assertEqual(lines[0]["result"]["serverInfo"]["version"], "1.0.0")
            self.assertGreaterEqual(len(lines[1]["result"]["tools"]), 37)
            tool_names = {t["name"] for t in lines[1]["result"]["tools"]}
            for expected in (
                "gui_sessions",
                "gui_diff_sessions",
                "gui_compare_builds",
                "gui_responsive_audit",
                "gui_a11y_audit",
                "gui_perf",
                "gui_approve_baseline",
                "gui_prune",
            ):
                self.assertIn(expected, tool_names)
            self.assertEqual(lines[2]["id"], 3)
            self.assertFalse(lines[2]["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
