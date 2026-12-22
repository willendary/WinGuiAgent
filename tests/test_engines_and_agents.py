# -*- coding: utf-8 -*-
"""Integration and failure-injection tests for the 5 Engines and 7 Specialized Agents (including OrchestratorAgent)."""
from __future__ import annotations

import pathlib
import tempfile
import unittest

from win_gui_agent.config import WinGuiSettings
from win_gui_agent.core import (
    CancellationSource,
    PlanStep,
    TaskPlan,
    TaskStatus,
    VerificationStatus,
)
from win_gui_agent.engines.adapter import VirtualDesktopAdapter
from win_gui_agent.errors import ApprovalRequiredError
from win_gui_agent.platform import WinGuiPlatform


class TestEnginesAndAgents(unittest.TestCase):
    def _make_platform(self, tmp_dir: str, *, security_mode: str = "interactive") -> tuple[WinGuiPlatform, VirtualDesktopAdapter, pathlib.Path]:
        root = pathlib.Path(tmp_dir)
        settings = WinGuiSettings.load(cli_overrides={"security_mode": security_mode})
        settings.memory.db_path = str(root / "mem.sqlite3")
        adapter = VirtualDesktopAdapter(workspace_root=root / "ws")
        plat = WinGuiPlatform(settings=settings, adapter=adapter)
        return plat, adapter, root / "ws"

    def test_e2e_notepad_report_creation_and_real_disk_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plat, _adapter, ws = self._make_platform(tmp)
            try:
                task = plat.orchestrator.start_task(
                    "Abra o Bloco de Notas, escreva 'Relatorio financeiro auditado' e salve como relatorio_audit.txt"
                )
                self.assertEqual(task.status, TaskStatus.COMPLETED)
                self.assertTrue(all(v.status == VerificationStatus.SUCCESS for v in task.step_verifications.values()))
                saved = ws / "relatorio_audit.txt"
                self.assertTrue(saved.is_file())
                self.assertIn("Relatorio financeiro auditado", saved.read_text(encoding="utf-8"))
                self.assertGreater(plat.memory.stats()["total_entries"], 0)
            finally:
                plat.shutdown()

    def test_destructive_action_pauses_for_human_approval_and_resumes_only_with_human(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plat, _adapter, ws = self._make_platform(tmp)
            try:
                target = ws / "lixo.txt"
                target.write_text("temporario", encoding="utf-8")

                task = plat.orchestrator.start_task(f"Excluir arquivo {target}")
                self.assertEqual(task.status, TaskStatus.AWAITING_APPROVAL)
                self.assertTrue(target.is_file(), "Arquivo nao pode ser excluido antes da aprovacao humana")
                aid = task.approvals[0].approval_id

                # AI model attempting to self-approve must be rejected
                with self.assertRaises(ApprovalRequiredError):
                    plat.orchestrator.decide_approval(aid, approved=True, decided_by="ai")
                self.assertTrue(target.is_file())

                # Human approval resumes and removes file with disk verification
                dec, resumed = plat.orchestrator.decide_approval(aid, approved=True, decided_by="carlos.ops", resume=True)
                self.assertTrue(dec.approved)
                self.assertIsNotNone(resumed)
                assert resumed is not None
                self.assertEqual(resumed.status, TaskStatus.COMPLETED)
                self.assertFalse(target.exists())
            finally:
                plat.shutdown()

    def test_human_rejection_halts_destructive_action_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plat, _adapter, ws = self._make_platform(tmp)
            try:
                target = ws / "importante.txt"
                target.write_text("nao apagar", encoding="utf-8")
                task = plat.orchestrator.start_task(f"Excluir arquivo {target}")
                aid = task.approvals[0].approval_id
                _, updated = plat.orchestrator.decide_approval(aid, approved=False, decided_by="maria.sec", comment="Bloqueado")
                assert updated is not None
                self.assertEqual(updated.status, TaskStatus.FAILED)
                self.assertTrue(target.is_file())
            finally:
                plat.shutdown()

    def test_recovery_dismisses_unexpected_modal_dialog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plat, adapter, _ws = self._make_platform(tmp)
            try:
                sid = adapter.spawn_app("erp_financeiro", focus=True)
                adapter.inject_failure_state(sid, unexpected_dialog="Aviso de manutencao programada")
                adapter.inject_failure_state(sid, rename_element=("Novo Lancamento", "Criar Lancamento"))
                plan = TaskPlan(
                    goal="Clicar em Novo Lancamento",
                    steps=[
                        PlanStep(
                            step_id="s1",
                            title="Abrir formulario Novo Lancamento",
                            action="click",
                            parameters={"name": "Novo Lancamento", "automation_id": "BtnNewEntry"},
                            validation_criteria=[{"kind": "dialog_open", "value": "Novo Lancamento"}],
                        )
                    ],
                )
                task = plat.orchestrator.start_task(plan.goal, plan=plan, session_id=sid)
                self.assertEqual(task.status, TaskStatus.COMPLETED)
            finally:
                plat.shutdown()

    def test_recovery_handles_hung_window_without_infinite_loop_and_crash_aborts_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plat, adapter, _ws = self._make_platform(tmp)
            try:
                sid = adapter.spawn_app("erp_financeiro", focus=True)
                adapter.inject_failure_state(sid, responsive=False)
                plan = TaskPlan(
                    goal="Clicar em janela travada",
                    steps=[
                        PlanStep(
                            step_id="s1",
                            title="Clicar em Relatorios",
                            action="click",
                            parameters={"name": "Relatorios"},
                            validation_criteria=[{"kind": "state_changed"}],
                        )
                    ],
                )
                hung_task = plat.orchestrator.start_task(plan.goal, plan=plan, session_id=sid)
                self.assertEqual(hung_task.status, TaskStatus.FAILED)
                self.assertLessEqual(len(hung_task.actions), 3)

                # Crash aborts on first attempt without blind retry
                sid2 = adapter.spawn_app("notepad", focus=True)
                adapter.inject_failure_state(sid2, crashed=True)
                crash_plan = TaskPlan(
                    goal="Digitar em app com crash",
                    steps=[PlanStep(step_id="s1", title="Digitar", action="type_text", parameters={"text": "oi"})],
                )
                crash_task = plat.orchestrator.start_task(crash_plan.goal, plan=crash_plan, session_id=sid2)
                self.assertEqual(crash_task.status, TaskStatus.FAILED)
                self.assertEqual(len(crash_task.actions), 1)
            finally:
                plat.shutdown()

    def test_cancellation_and_read_only_policy_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plat, _adapter, _ws = self._make_platform(tmp, security_mode="read_only")
            try:
                # Mutating task is blocked in read_only mode
                t_blocked = plat.orchestrator.start_task("Abra o Bloco de Notas e escreva 'teste'")
                self.assertEqual(t_blocked.status, TaskStatus.FAILED)
                self.assertIn("read_only", t_blocked.error)

                # Pre-cancelled task stops cleanly with CANCELLED status
                cs = CancellationSource()
                cs.cancel("Cancelado antes de iniciar")
                t_cancel = plat.orchestrator.start_task("Inspecionar janela ativa", cancel_source=cs)
                self.assertEqual(t_cancel.status, TaskStatus.CANCELLED)
            finally:
                plat.shutdown()

    def test_preconditions_evaluation_per_task_token_delta_and_erp_workflow(self) -> None:
        from win_gui_agent.core.contracts import TokenUsage

        with tempfile.TemporaryDirectory() as tmp:
            plat, _adapter, _ws = self._make_platform(tmp)
            try:
                # Seed cumulative usage before task 1 to confirm per-task isolation
                plat.provider_router.record_usage(TokenUsage(prompt_tokens=100, completion_tokens=50, total_tokens=150, estimated_cost_usd=0.001))

                task = plat.orchestrator.start_task("Criar novo lançamento 'Fechamento Trimestral Q4' no ERP Financeiro")
                self.assertEqual(task.status, TaskStatus.COMPLETED)
                self.assertIsNotNone(task.plan)
                assert task.plan is not None
                self.assertEqual(len(task.plan.steps), 4)
                self.assertEqual(task.token_usage.total_tokens, 0)
                pre_ev = [e for a in task.actions for e in a.evidences if e.kind == "precondition"]
                self.assertGreaterEqual(len(pre_ev), 3)
                self.assertTrue(all(a.preconditions_met for a in task.actions))
            finally:
                plat.shutdown()


if __name__ == "__main__":
    unittest.main()
