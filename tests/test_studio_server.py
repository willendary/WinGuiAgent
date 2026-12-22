# -*- coding: utf-8 -*-
"""End-to-end HTTP API & security tests for WinGuiAgent Studio Web UI server."""
from __future__ import annotations

import json
import pathlib
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from typing import Any

from win_gui_agent.config import WinGuiSettings
from win_gui_agent.engines.adapter import VirtualDesktopAdapter
from win_gui_agent.platform import WinGuiPlatform
from win_gui_agent.studio_server import create_studio_server


class TestStudioServer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wga_studio_test_")
        root = pathlib.Path(self._tmp.name)
        settings = WinGuiSettings.load()
        settings.memory.db_path = str(root / "memory.sqlite3")
        adapter = VirtualDesktopAdapter(workspace_root=root / "ws")
        self.platform = WinGuiPlatform(settings=settings, adapter=adapter)
        self.server = create_studio_server(self.platform, host="127.0.0.1", port=0)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.platform.shutdown()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> tuple[int, Any]:
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8")
                ctype = resp.headers.get("Content-Type", "")
                return resp.status, (json.loads(raw) if "application/json" in ctype else raw)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                return exc.code, json.loads(raw)
            except json.JSONDecodeError:
                return exc.code, raw

    def test_studio_html_and_all_five_workspace_apis(self) -> None:
        st, html_doc = self._req("GET", "/studio")
        self.assertEqual(st, 200)
        self.assertIn("WinGuiAgent Studio", html_doc)
        self.assertIn("Chat de Automação", html_doc)
        self.assertIn("Monitor Visual", html_doc)

        # 1. Dashboard
        st, dash = self._req("GET", "/api/studio/dashboard")
        self.assertEqual(st, 200)
        self.assertEqual(dash["backend"], "virtual_sandbox")
        self.assertGreaterEqual(len(dash["detected_apps"]), 1)

        # 2. Monitor Visual
        st, mon = self._req("GET", "/api/studio/monitor")
        self.assertEqual(st, 200)
        self.assertIn("<svg", mon["preview_svg"])
        self.assertGreater(len(mon["snapshot"]["elements"]), 0)

        # 3. Chat: plan & run Notepad task
        st, plan_res = self._req("POST", "/api/studio/plan", {"goal": "Abra o Bloco de Notas e salve rel.txt"})
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(plan_res["plan"]["steps"]), 3)

        st, run_res = self._req(
            "POST",
            "/api/studio/run",
            {"goal": "Abra o Bloco de Notas, escreva 'Teste Studio OK' e salve como studio_ok.txt"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(run_res["task"]["status"], "COMPLETED")

        # 4. Critical operation -> awaiting approval -> human approval via API -> completed
        st, crit_res = self._req("POST", "/api/studio/run", {"goal": "Excluir arquivo temp_studio.txt"})
        self.assertEqual(st, 200)
        self.assertEqual(crit_res["task"]["status"], "AWAITING_APPROVAL")
        aid = crit_res["task"]["approvals"][0]["approval_id"]

        st, dec_res = self._req(
            "POST",
            f"/api/studio/approvals/{aid}/decide",
            {"approved": True, "decided_by": "studio_human", "resume": True},
        )
        self.assertEqual(st, 200)
        self.assertEqual(dec_res["task"]["status"], "COMPLETED")

        # 5. Task Manager + Forensic Diagnostics
        st, tasks_res = self._req("GET", "/api/studio/tasks")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(tasks_res["tasks"]), 2)
        tid = tasks_res["tasks"][0]["task_id"]
        st, diag = self._req("GET", f"/api/studio/tasks/{tid}/diagnose")
        self.assertEqual(st, 200)
        self.assertEqual(diag["task_id"], tid)

        # 6. Settings: write-only API key must NEVER be returned in GET
        st, upd = self._req(
            "POST",
            "/api/studio/settings",
            {
                "ai": {"provider": "openai", "model": "gpt-4o-mini", "api_key": "sk-never-leak-this-key"},
                "security_mode": "interactive",
            },
        )
        self.assertEqual(st, 200)
        self.assertTrue(upd["settings"]["ai"]["api_key_configured"])
        self.assertNotIn("sk-never-leak-this-key", json.dumps(upd))

        st, cfg = self._req("GET", "/api/studio/settings")
        self.assertEqual(st, 200)
        self.assertNotIn("sk-never-leak-this-key", json.dumps(cfg))

        # 7. Plugins toggle, Memory clear, Audit logs
        st, tog = self._req("POST", "/api/studio/plugins/ocr_patterns/toggle", {"enabled": False})
        self.assertEqual(st, 200)
        st, clr = self._req("POST", "/api/studio/memory/clear", {})
        self.assertEqual(st, 200)
        st, audit = self._req("GET", "/api/studio/audit?limit=20")
        self.assertEqual(st, 200)
        self.assertGreater(len(audit["events"]), 0)

    def test_csrf_origin_and_bearer_auth_protection(self) -> None:
        st, _ = self._req("POST", "/api/studio/plan", {"goal": "oi"}, headers={"Origin": "https://evil.example.com"})
        self.assertEqual(st, 403)

        # Protected server with Bearer token
        sec_srv = create_studio_server(self.platform, host="127.0.0.1", port=0, auth_token="secret-tok-123")
        sec_port = sec_srv.server_address[1]
        t = threading.Thread(target=sec_srv.serve_forever, daemon=True)
        t.start()
        try:
            req_no_auth = urllib.request.Request(f"http://127.0.0.1:{sec_port}/api/studio/dashboard")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_no_auth, timeout=5)
            self.assertEqual(ctx.exception.code, 401)

            req_auth = urllib.request.Request(
                f"http://127.0.0.1:{sec_port}/api/studio/dashboard",
                headers={"Authorization": "Bearer secret-tok-123"},
            )
            with urllib.request.urlopen(req_auth, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
        finally:
            sec_srv.shutdown()
            sec_srv.server_close()

    def test_v21_events_export_inject_failure_and_cli_agent(self) -> None:
        import io
        from contextlib import redirect_stdout
        from win_gui_agent.client import main as cli_main

        # Inject unexpected dialog via Studio API and verify ERP task self-heals through it
        st, inj = self._req("POST", "/api/studio/monitor/inject-failure", {"unexpected_dialog": "Popup bloqueante"})
        self.assertEqual(st, 200)
        self.assertTrue(inj["ok"])
        self.assertTrue(inj["monitor"]["snapshot"]["dialogs"])

        st, erp = self._req(
            "POST",
            "/api/studio/run",
            {"goal": "Criar novo lançamento 'Fatura 901' no ERP Financeiro"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(erp["task"]["status"], "COMPLETED")
        tid = erp["task"]["task_id"]

        # Export full forensic report JSON
        st, exported = self._req("GET", f"/api/studio/tasks/{tid}/export")
        self.assertEqual(st, 200)
        self.assertEqual(exported["task"]["task_id"], tid)
        self.assertIn("diagnostics", exported)
        self.assertIn("audit_events", exported)
        self.assertIn("bus_events", exported)

        # EventBus feed endpoint
        st, evs = self._req("GET", "/api/studio/events?limit=25")
        self.assertEqual(st, 200)
        self.assertGreater(len(evs["events"]), 0)

        # CLI agent --goal --plan-only works cross-platform without Windows dependencies
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["agent", "--goal", "Criar novo lançamento 'CLI ERP' no ERP", "--plan-only", "--workspace", self._tmp.name])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(len(parsed["steps"]), 4)


if __name__ == "__main__":
    unittest.main()
