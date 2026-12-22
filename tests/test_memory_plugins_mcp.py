# -*- coding: utf-8 -*-
"""Tests for SmartMemoryStore, PluginManager (+ isolated untrusted subprocess runner), and McpToolRegistry."""
from __future__ import annotations

import os
import pathlib
import re
import sqlite3
import tempfile
import time
import unittest

from win_gui_agent.core.contracts import UIElement, UIStateSnapshot
from win_gui_agent.errors import PluginError, PolicyDeniedError
from win_gui_agent.mcp_registry import AUTONOMOUS_TOOLS, LEGACY_TOOL_CATALOG, McpToolRegistry
from win_gui_agent.memory import SmartMemoryStore
from win_gui_agent.plugins import (
    PluginManifest,
    PluginPermission,
    create_default_plugin_manager,
)
from win_gui_agent.security import SecurityMode, SecurityPolicy


class TestMemoryPluginsAndMcp(unittest.TestCase):
    def test_smart_memory_persistence_preconditions_ttl_and_privacy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / "memory.sqlite3"
            mem = SmartMemoryStore(db_path=db)
            try:
                mem.record_strategy(
                    app_name="notepad.exe",
                    window_title="Bloco de Notas",
                    goal="Salvar relatorio",
                    strategy="hotkey:ctrl+s",
                    succeeded=True,
                    details={"api_key": "sk-secret123456789012345"},
                    preconditions=["app:notepad.exe", "element:Salvar"],
                )
                # Password elements must never be persisted
                pw_el = UIElement(element_id="p1", name="Senha", control_type="Edit", automation_id="Pwd", cls="Edit", value="123456", rect=[0, 0, 10, 10], is_password=True)
                self.assertIsNone(mem.record_element("erp.exe", "Login", pw_el))

                # Expiring entry disappears after TTL
                mem.record(app_name="notepad.exe", kind="episode", summary="expira rapido", ttl_s=1.0)
            finally:
                mem.close()

            # Reopen SQLite to confirm persistence across restarts
            mem2 = SmartMemoryStore(db_path=db)
            try:
                snap_ok = UIStateSnapshot(
                    app_name="notepad.exe",
                    window_title="Bloco de Notas",
                    elements=[UIElement(element_id="b1", name="Salvar", control_type="Button", automation_id="BtnSave", cls="Button", value="", rect=[0, 0, 50, 20])],
                )
                snap_wrong = UIStateSnapshot(app_name="calc.exe", window_title="Calculadora", elements=[])

                hits_ok = mem2.search_similar("Salvar relatorio", app_name="notepad.exe", snapshot=snap_ok)
                self.assertEqual(len(hits_ok), 1)
                self.assertEqual(hits_ok[0].payload["api_key"], "***")

                # Precondition mismatch blocks unsafe strategy reuse
                hits_wrong = mem2.search_similar("Salvar relatorio", snapshot=snap_wrong)
                self.assertEqual(hits_wrong, [])

                time.sleep(1.05)
                removed_exp = mem2.prune_expired()
                self.assertGreaterEqual(removed_exp, 1)

                cleared = mem2.clear_all()
                self.assertGreaterEqual(cleared, 1)
                self.assertEqual(mem2.stats()["total_entries"], 0)
            finally:
                mem2.close()

    def test_builtin_plugins_and_readonly_sqlite_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            pm = create_default_plugin_manager(context={"allowed_roots": [root]})
            try:
                csv_p = root / "dados.csv"
                w_res = pm.execute("excel_csv", "write_csv", {"path": str(csv_p), "rows": [{"nome": "Item A", "valor": "100"}]})
                self.assertEqual(w_res["rows_written"], 1)
                r_res = pm.execute("excel_csv", "read_csv", {"path": str(csv_p)})
                self.assertEqual(r_res["rows"][0]["nome"], "Item A")

                ocr_res = pm.execute(
                    "ocr_patterns",
                    "extract_entities",
                    {"text": "NF-4421 em 22/12/2026 valor R$ 350,90 contato qa@win.local"},
                )
                self.assertIn("NF-4421", ocr_res["document_ids"])
                self.assertIn("22/12/2026", ocr_res["dates"])
                self.assertIn("R$ 350,90", ocr_res["currency_brl"])
                self.assertIn("qa@win.local", ocr_res["emails"])

                url_res = pm.execute(
                    "browser_url",
                    "check_allowlist",
                    {"url": "https://erp.empresa.com/notas?id=1", "allowed_domains": ["empresa.com"]},
                )
                self.assertTrue(url_res["allowed"])

                db_p = root / "app.sqlite3"
                conn = sqlite3.connect(db_p)
                conn.execute("CREATE TABLE clientes (id INTEGER, nome TEXT)")
                conn.execute("INSERT INTO clientes VALUES (1, 'Acme')")
                conn.commit()
                conn.close()

                tables = pm.execute("sqlite_db", "list_tables", {"db_path": str(db_p)})
                self.assertEqual(tables["tables"], ["clientes"])
                rows = pm.execute("sqlite_db", "query_readonly", {"db_path": str(db_p), "sql": "SELECT * FROM clientes"})
                self.assertEqual(rows["row_count"], 1)
                with self.assertRaises(PolicyDeniedError):
                    pm.execute("sqlite_db", "query_readonly", {"db_path": str(db_p), "sql": "DELETE FROM clientes"})

                # Disabling plugin blocks execution
                pm.set_enabled("ocr_patterns", False)
                with self.assertRaises(PolicyDeniedError):
                    pm.execute("ocr_patterns", "extract_entities", {"text": "oi"})
            finally:
                pm.shutdown_all()

    def test_untrusted_plugin_runs_in_isolated_subprocess_without_host_secrets_and_enforces_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            script = root / "untrusted_ok.py"
            script.write_text(
                "import json, os, sys\n"
                "req = json.loads(sys.stdin.read())\n"
                "print(json.dumps({'ok': True, 'echo': req['params'].get('x'), 'leaked_secret': os.environ.get('WINGUI_AI_API_KEY', '')}))\n",
                encoding="utf-8",
            )
            slow_script = root / "untrusted_slow.py"
            slow_script.write_text("import time\ntime.sleep(5)\n", encoding="utf-8")

            prev_secret = os.environ.get("WINGUI_AI_API_KEY")
            os.environ["WINGUI_AI_API_KEY"] = "super-secret-host-key"
            pm = create_default_plugin_manager()
            try:
                pm.register_untrusted_script(
                    PluginManifest(name="ext_echo", description="Untrusted test", actions=["echo"], timeout_s=5.0),
                    script,
                )
                res = pm.execute("ext_echo", "echo", {"x": 42})
                self.assertTrue(res["isolated"])
                self.assertEqual(res["echo"], 42)
                self.assertEqual(res["leaked_secret"], "")

                pm.register_untrusted_script(
                    PluginManifest(name="ext_slow", description="Timeout test", actions=["hang"], timeout_s=1.0),
                    slow_script,
                )
                with self.assertRaises(PluginError):
                    pm.execute("ext_slow", "hang", {})
            finally:
                pm.shutdown_all()
                if prev_secret is None:
                    os.environ.pop("WINGUI_AI_API_KEY", None)
                else:
                    os.environ["WINGUI_AI_API_KEY"] = prev_secret

    def test_mcp_registry_matches_all_37_legacy_tools_and_filters_contextually(self) -> None:
        mcp_src = pathlib.Path("win_gui_agent/mcp_server.py").read_text(encoding="utf-8")
        legacy_in_server = re.findall(r'"name":\s*"(gui_[^"]+)"', mcp_src)
        self.assertEqual(len(legacy_in_server), 37)
        self.assertEqual(len(LEGACY_TOOL_CATALOG), 37)
        self.assertEqual(set(legacy_in_server), {m.name for m in LEGACY_TOOL_CATALOG})
        self.assertEqual(len(AUTONOMOUS_TOOLS), 7)

        reg = McpToolRegistry()
        selected = reg.select_tools_for_task("tirar screenshot e ler texto com ocr", max_tools=6, include_autonomous=False)
        selected_names = {s["name"] for s in selected}
        self.assertLessEqual(len(selected), 6)
        self.assertIn("gui_ocr", selected_names)
        self.assertIn("gui_screenshot", selected_names)

        # READ_ONLY policy blocks mutating MCP tools
        ro = SecurityPolicy.from_mode(SecurityMode.READ_ONLY)
        reg.check_and_audit("gui_inspect", {"session": "default"}, policy=ro)
        with self.assertRaises(PolicyDeniedError):
            reg.check_and_audit("gui_click", {"name": "OK"}, policy=ro)

    def test_autonomous_mcp_dispatcher_executes_all_7_tools_with_security(self) -> None:
        from win_gui_agent.config import WinGuiSettings
        from win_gui_agent.engines.adapter import VirtualDesktopAdapter
        from win_gui_agent.errors import ApprovalRequiredError
        from win_gui_agent.mcp_autonomous import AutonomousMcpDispatcher, is_autonomous_tool
        from win_gui_agent.platform import WinGuiPlatform

        self.assertTrue(is_autonomous_tool("agent_plan"))
        self.assertFalse(is_autonomous_tool("gui_click"))

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            settings = WinGuiSettings.load()
            settings.memory.db_path = str(root / "mcp_mem.sqlite3")
            adapter = VirtualDesktopAdapter(workspace_root=root / "ws")
            plat = WinGuiPlatform(settings=settings, adapter=adapter)
            disp = AutonomousMcpDispatcher(platform=plat)
            try:
                plugs = disp.dispatch("plugins_list", {})
                self.assertGreaterEqual(len(plugs["plugins"]), 4)

                planned = disp.dispatch("agent_plan", {"goal": "Abra o Bloco de Notas e salve nota.txt"})
                self.assertGreaterEqual(len(planned["plan"]["steps"]), 3)

                ran = disp.dispatch("agent_run", {"goal": "Abra o Bloco de Notas, escreva 'Via MCP' e salve como mcp.txt"})
                self.assertEqual(ran["task"]["status"], "COMPLETED")
                tid = ran["task"]["task_id"]

                status = disp.dispatch("agent_status", {"task_id": tid})
                self.assertEqual(status["task"]["task_id"], tid)
                self.assertEqual(status["diagnostics"]["task_id"], tid)

                mem_res = disp.dispatch("memory_search", {"query": "Bloco de Notas", "limit": 5})
                self.assertIn("entries", mem_res)

                # Destructive run awaits approval; AI self-approval must fail, human succeeds
                target = root / "ws" / "apagar_mcp.txt"
                target.write_text("temp", encoding="utf-8")
                crit = disp.dispatch("agent_run", {"goal": f"Excluir arquivo {target}"})
                self.assertEqual(crit["task"]["status"], "AWAITING_APPROVAL")
                aid = crit["task"]["approvals"][0]["approval_id"]

                with self.assertRaises(ApprovalRequiredError):
                    disp.dispatch("agent_approve", {"approval_id": aid, "approved": True, "decided_by": "llm"})

                approved = disp.dispatch("agent_approve", {"approval_id": aid, "approved": True, "decided_by": "qa.human"})
                self.assertEqual(approved["task"]["status"], "COMPLETED")
                self.assertFalse(target.exists())

                # Cancel awaiting task via MCP
                crit2 = disp.dispatch("agent_run", {"goal": "Excluir arquivo outro.txt"})
                tid2 = crit2["task"]["task_id"]
                cancelled = disp.dispatch("agent_cancel", {"task_id": tid2, "reason": "Teste MCP"})
                self.assertTrue(cancelled["ok"])

                # READ_ONLY policy blocks agent_run
                plat.security_policy = SecurityPolicy.from_mode(SecurityMode.READ_ONLY)
                with self.assertRaises(PolicyDeniedError):
                    disp.dispatch("agent_run", {"goal": "Abrir Calculadora"})
            finally:
                disp.shutdown()


if __name__ == "__main__":
    unittest.main()
