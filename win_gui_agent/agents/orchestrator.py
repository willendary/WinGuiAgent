# -*- coding: utf-8 -*-
"""Orchestrator Agent: end-to-end autonomous task coordination across all specialized agents."""
from __future__ import annotations

import pathlib
import threading
import time
from typing import Any

from win_gui_agent.agents.base import BaseAgent
from win_gui_agent.agents.specialized import (
    ExecutionAgent,
    PlanningAgent,
    RecoveryAgent,
    SecurityAgent,
    ValidationAgent,
    VisionAgent,
)
from win_gui_agent.ai.providers import ProviderRouter
from win_gui_agent.config import ExecutionLimitsConfig
from win_gui_agent.core.cancellation import (
    BudgetExceededError,
    CancellationSource,
    ExecutionBudget,
    TaskCancelledError,
)
from win_gui_agent.core.contracts import (
    ApprovalDecision,
    Evidence,
    PlanStep,
    StepStatus,
    TaskExecutionRecord,
    TaskPlan,
    TaskStatus,
    TokenUsage,
    VerificationResult,
    VerificationStatus,
)
from win_gui_agent.core.events import EventBus
from win_gui_agent.core.observability import AuditLogger, TaskTracer, diagnose_task_failure
from win_gui_agent.errors import ApprovalRequiredError, PolicyDeniedError
from win_gui_agent.logging_config import get_logger
from win_gui_agent.memory.store import SmartMemoryStore

_log = get_logger("agents.orchestrator")


class OrchestratorAgent(BaseAgent):
    """Coordinates Vision, Planning, Security, Execution, Validation, and Recovery agents."""

    agent_name = "orchestrator_agent"
    role = "orchestrator"

    def __init__(
        self,
        *,
        vision: VisionAgent,
        planning: PlanningAgent,
        security: SecurityAgent,
        execution: ExecutionAgent,
        validation: ValidationAgent,
        recovery: RecoveryAgent,
        memory: SmartMemoryStore | None = None,
        provider_router: ProviderRouter | None = None,
        limits: ExecutionLimitsConfig | None = None,
        event_bus: EventBus | None = None,
        audit_logger: AuditLogger | None = None,
        task_tracer: TaskTracer | None = None,
        default_save_dir: str | pathlib.Path | None = None,
    ) -> None:
        super().__init__(event_bus=event_bus, audit_logger=audit_logger)
        self.vision = vision
        self.planning = planning
        self.security = security
        self.execution = execution
        self.validation = validation
        self.recovery = recovery
        self.memory = memory
        self.provider_router = provider_router or ProviderRouter()
        self.limits = limits or ExecutionLimitsConfig()
        self.task_tracer = task_tracer or TaskTracer()
        self.default_save_dir = default_save_dir

        self._lock = threading.RLock()
        self._tasks: dict[str, TaskExecutionRecord] = {}
        self._cancel_sources: dict[str, CancellationSource] = {}
        self._budgets: dict[str, ExecutionBudget] = {}
        self._step_sessions: dict[str, str | None] = {}
        self._approved_tokens: dict[tuple[str, str], tuple[str, str]] = {}
        self._usage_baselines: dict[str, TokenUsage] = {}

    def _new_budget(self) -> ExecutionBudget:
        return ExecutionBudget(
            max_steps=self.limits.max_steps,
            max_total_retries=self.limits.max_total_retries,
            max_duration_s=self.limits.max_duration_s,
            max_tokens=self.limits.max_tokens,
            max_cost_usd=self.limits.max_cost_usd,
            max_identical_attempts=self.limits.max_identical_actions,
        )

    def plan_task(
        self,
        goal: str,
        *,
        session_id: str | None = None,
        save_dir: str | pathlib.Path | None = None,
    ) -> TaskPlan:
        snap = None
        try:
            snap = self.vision.observe(session_id, force_refresh=True)
            self.security.inspect_snapshot_for_injection(snap)
        except Exception as exc:
            _log.warning("plan_task_observe_failed", extra={"data": {"error": str(exc), "session_id": session_id}})
            snap = None
        return self.planning.create_plan(
            goal,
            snapshot=snap,
            default_save_dir=save_dir or self.default_save_dir,
        )

    def start_task(
        self,
        goal: str,
        *,
        plan: TaskPlan | None = None,
        session_id: str | None = None,
        save_dir: str | pathlib.Path | None = None,
        cancel_source: CancellationSource | None = None,
        background: bool = False,
    ) -> TaskExecutionRecord:
        task = TaskExecutionRecord(
            request=goal,
            session_id=session_id or "default",
            status=TaskStatus.PLANNING,
            agents_involved=[
                self.agent_name,
                self.vision.agent_name,
                self.planning.agent_name,
                self.security.agent_name,
                self.execution.agent_name,
                self.validation.agent_name,
                self.recovery.agent_name,
            ],
        )
        cs = cancel_source or CancellationSource()
        budget = self._new_budget()
        base_usage = self.provider_router.total_usage
        with self._lock:
            self._tasks[task.task_id] = task
            self._cancel_sources[task.task_id] = cs
            self._budgets[task.task_id] = budget
            self._step_sessions[task.task_id] = session_id
            self._usage_baselines[task.task_id] = TokenUsage(
                prompt_tokens=base_usage.prompt_tokens,
                completion_tokens=base_usage.completion_tokens,
                total_tokens=base_usage.total_tokens,
                estimated_cost_usd=base_usage.estimated_cost_usd,
            )

        self.emit("task.started", {"task_id": task.task_id, "goal": goal}, correlation_id=task.correlation_id)
        self.audit("task_started", {"goal": goal}, task_id=task.task_id, correlation_id=task.correlation_id)

        if plan is not None:
            errs = plan.validate()
            if errs:
                raise ValueError("Plano invalido: " + "; ".join(errs))
            task.plan = plan
        else:
            snap = None
            try:
                snap = self.vision.observe(session_id, force_refresh=True, correlation_id=task.correlation_id)
                self.security.inspect_snapshot_for_injection(snap, task_id=task.task_id, correlation_id=task.correlation_id)
            except Exception as exc:
                _log.warning("start_task_observe_failed", extra={"data": {"task_id": task.task_id, "error": str(exc)}})
                self.audit(
                    "observe_warning",
                    {"phase": "planning", "error": str(exc)},
                    task_id=task.task_id,
                    correlation_id=task.correlation_id,
                    status="warning",
                )
                snap = None
            task.plan = self.planning.create_plan(
                goal,
                snapshot=snap,
                default_save_dir=save_dir or self.default_save_dir,
                task_id=task.task_id,
                correlation_id=task.correlation_id,
            )

        self.task_tracer.save(task)

        if background:
            t = threading.Thread(
                target=self._execute_loop,
                args=(task.task_id,),
                name=f"wga-task-{task.task_id}",
                daemon=True,
            )
            t.start()
            return task

        self._execute_loop(task.task_id)
        return task

    def cancel_task(self, task_id: str, reason: str = "Cancelado pelo usuario") -> bool:
        with self._lock:
            cs = self._cancel_sources.get(task_id)
            task = self._tasks.get(task_id)
        if cs is None or task is None:
            return False
        cs.cancel(reason)
        if task.status in (TaskStatus.PENDING, TaskStatus.PLANNING, TaskStatus.AWAITING_APPROVAL):
            task.status = TaskStatus.CANCELLED
            task.error = reason
            task.summary = f"Tarefa cancelada: {reason}"
            task.ended_at = time.time()
            task.duration_s = max(0.0, task.ended_at - task.started_at)
            self.task_tracer.save(task)
            self.emit("task.cancelled", {"task_id": task_id, "reason": reason}, correlation_id=task.correlation_id)
            self.audit("task_cancelled", {"reason": reason}, task_id=task_id, correlation_id=task.correlation_id, status="warning")
        return True

    def decide_approval(
        self,
        approval_id: str,
        *,
        approved: bool,
        decided_by: str = "human",
        comment: str = "",
        resume: bool = True,
    ) -> tuple[ApprovalDecision, TaskExecutionRecord | None]:
        decision = self.security.approval_manager.decide_approval(
            approval_id,
            approved=approved,
            decided_by=decided_by,
            comment=comment,
        )
        req = self.security.approval_manager.get_request(approval_id)
        if req is None:
            return decision, None

        with self._lock:
            task = self._tasks.get(req.task_id)
            if task is not None:
                for p in task.approvals:
                    if p.approval_id == approval_id:
                        p.status = req.status
                if approved:
                    self._approved_tokens[(req.task_id, req.step_id)] = (approval_id, decision.token)

        corr = task.correlation_id if task else ""
        self.emit(
            "security.approval_decided",
            {"approval_id": approval_id, "approved": approved, "decided_by": decided_by, "task_id": req.task_id},
            correlation_id=corr,
        )
        self.audit("approval_decided", decision.to_dict(), task_id=req.task_id, correlation_id=corr)

        if task is None:
            return decision, None

        if not approved:
            if task.plan is not None:
                for step in task.plan.steps:
                    if step.step_id == req.step_id:
                        step.status = StepStatus.REJECTED
            task.status = TaskStatus.FAILED
            task.error = f"Etapa '{req.step_id}' rejeitada por {decided_by}: {comment or 'sem comentario'}."
            task.summary = task.error
            task.ended_at = time.time()
            task.duration_s = max(0.0, task.ended_at - task.started_at)
            task.verification = VerificationResult(
                status=VerificationStatus.FAILED,
                summary=task.error,
                evidences=[Evidence(kind="human_approval", summary=task.error, passed=False)],
            )
            self.task_tracer.save(task)
            self.emit("task.failed", {"task_id": task.task_id, "error": task.error}, correlation_id=task.correlation_id)
            return decision, task

        if resume and task.status == TaskStatus.AWAITING_APPROVAL:
            self._execute_loop(task.task_id)
        return decision, task

    def _execute_loop(self, task_id: str) -> None:
        with self._lock:
            task = self._tasks[task_id]
            cs = self._cancel_sources[task_id]
            budget = self._budgets[task_id]
            session_id = self._step_sessions.get(task_id)

        if task.plan is None:
            task.status = TaskStatus.FAILED
            task.error = "Tarefa sem plano estruturado."
            task.ended_at = time.time()
            task.duration_s = max(0.0, task.ended_at - task.started_at)
            self.task_tracer.save(task)
            return

        token = cs.token
        task.status = TaskStatus.RUNNING
        completed_ids: set[str] = {
            s.step_id for s in task.plan.steps if s.status in (StepStatus.VERIFIED, StepStatus.RECOVERED)
        }

        try:
            for step in task.plan.steps:
                token.raise_if_cancelled()
                budget.check_time()

                if step.step_id in completed_ids:
                    continue

                missing_deps = [d for d in step.depends_on if d not in completed_ids]
                if missing_deps:
                    step.status = StepStatus.SKIPPED
                    continue

                with self._lock:
                    approved_pair = self._approved_tokens.pop((task.task_id, step.step_id), None)

                if approved_pair is None:
                    needs_app, _op_cls, _reason, req = self.security.evaluate_step(
                        task.task_id, step, correlation_id=task.correlation_id
                    )
                    if needs_app and req is not None:
                        step.status = StepStatus.AWAITING_APPROVAL
                        task.status = TaskStatus.AWAITING_APPROVAL
                        task.approvals.append(req)
                        task.summary = f"Aguardando aprovacao humana para '{step.title}' ({req.operation_class})."
                        self.task_tracer.save(task)
                        self.emit(
                            "task.awaiting_approval",
                            {"task_id": task.task_id, "step_id": step.step_id, "approval": req.to_dict()},
                            correlation_id=task.correlation_id,
                        )
                        return
                    approval_id, approval_token = "", ""
                else:
                    approval_id, approval_token = approved_pair

                step_ok = self._run_step_with_recovery(
                    task=task,
                    step=step,
                    session_id=session_id,
                    token=token,
                    budget=budget,
                    approval_id=approval_id,
                    approval_token=approval_token,
                )
                if task.actions:
                    new_sid = task.actions[-1].result.get("session_id")
                    if new_sid:
                        session_id = str(new_sid)
                        with self._lock:
                            self._step_sessions[task.task_id] = session_id

                if step_ok:
                    completed_ids.add(step.step_id)
                else:
                    break

            total_steps = len(task.plan.steps)
            verified_steps = [
                s
                for s in task.plan.steps
                if s.step_id in task.step_verifications
                and task.step_verifications[s.step_id].status == VerificationStatus.SUCCESS
            ]
            partial_any = any(
                v.status == VerificationStatus.PARTIAL for v in task.step_verifications.values()
            )
            all_ev = [ev for v in task.step_verifications.values() for ev in v.evidences]
            if total_steps > 0 and len(verified_steps) == total_steps:
                task.status = TaskStatus.COMPLETED
                task.summary = f"Todas as {total_steps} etapa(s) concluidas e comprovadas por evidencia."
                task.verification = VerificationResult(
                    status=VerificationStatus.SUCCESS,
                    summary=task.summary,
                    evidences=all_ev,
                    confidence=0.95,
                )
            elif verified_steps or partial_any:
                task.status = TaskStatus.PARTIAL
                task.summary = f"Conclusao parcial: {len(verified_steps)}/{total_steps} etapa(s) verificadas com sucesso."
                task.verification = VerificationResult(
                    status=VerificationStatus.PARTIAL,
                    summary=task.summary,
                    evidences=all_ev,
                    confidence=round(len(verified_steps) / max(1, total_steps), 2),
                )
            else:
                task.status = TaskStatus.FAILED
                first_err = next((a.error for a in reversed(task.actions) if a.error), None)
                if not first_err:
                    first_err = next((v.summary for v in task.step_verifications.values() if v.status != VerificationStatus.SUCCESS), "Nenhuma etapa verificada com sucesso.")
                task.error = first_err
                task.summary = f"Tarefa falhou: {first_err}"
                task.verification = VerificationResult(
                    status=VerificationStatus.FAILED,
                    summary=task.summary,
                    evidences=all_ev,
                    confidence=0.9,
                )

        except TaskCancelledError as exc:
            task.status = TaskStatus.CANCELLED
            task.error = str(exc)
            task.summary = f"Tarefa cancelada: {exc}"
        except (BudgetExceededError, PolicyDeniedError, ApprovalRequiredError) as exc:
            task.status = TaskStatus.FAILED
            task.error = str(exc)
            task.summary = f"Execucao interrompida: {exc}"
            task.verification = VerificationResult(
                status=VerificationStatus.FAILED,
                summary=task.summary,
                evidences=[Evidence(kind="process_state", summary=str(exc), passed=False)],
            )
        except Exception as exc:
            task.status = TaskStatus.FAILED
            task.error = f"Erro inesperado no orquestrador: {exc}"
            task.summary = task.error
        finally:
            cur_usage = self.provider_router.total_usage
            with self._lock:
                base_u = self._usage_baselines.get(task.task_id)
                if task.status != TaskStatus.AWAITING_APPROVAL:
                    self._usage_baselines.pop(task.task_id, None)
            if base_u is not None:
                task.token_usage = TokenUsage(
                    prompt_tokens=max(0, cur_usage.prompt_tokens - base_u.prompt_tokens),
                    completion_tokens=max(0, cur_usage.completion_tokens - base_u.completion_tokens),
                    total_tokens=max(0, cur_usage.total_tokens - base_u.total_tokens),
                    estimated_cost_usd=round(max(0.0, cur_usage.estimated_cost_usd - base_u.estimated_cost_usd), 6),
                )
            else:
                task.token_usage = TokenUsage(
                    prompt_tokens=cur_usage.prompt_tokens,
                    completion_tokens=cur_usage.completion_tokens,
                    total_tokens=cur_usage.total_tokens,
                    estimated_cost_usd=cur_usage.estimated_cost_usd,
                )
            if task.status != TaskStatus.AWAITING_APPROVAL:
                task.ended_at = time.time()
                task.duration_s = max(0.0, task.ended_at - task.started_at)
                if self.memory is not None:
                    self.memory.working.clear_task(task.task_id)
                self.task_tracer.save(task)
                self.emit(
                    "task.finished",
                    {"task_id": task.task_id, "status": str(task.status), "summary": task.summary, "error": task.error},
                    correlation_id=task.correlation_id,
                )
                self.audit(
                    "task_finished",
                    {"status": str(task.status), "summary": task.summary, "error": task.error},
                    task_id=task.task_id,
                    correlation_id=task.correlation_id,
                    status="error" if task.status == TaskStatus.FAILED else "ok",
                )

    def _run_step_with_recovery(
        self,
        *,
        task: TaskExecutionRecord,
        step: PlanStep,
        session_id: str | None,
        token: Any,
        budget: ExecutionBudget,
        approval_id: str,
        approval_token: str,
    ) -> bool:
        step.status = StepStatus.RUNNING
        attempt = 0
        while True:
            token.raise_if_cancelled()
            attempt += 1

            action_rec, before_snap, after_snap = self.execution.run_step(
                task.task_id,
                step,
                session_id=session_id,
                cancel_token=token,
                budget=budget,
                approval_id=approval_id,
                approval_token=approval_token,
                attempt=attempt,
                correlation_id=task.correlation_id,
            )
            approval_id, approval_token = "", ""
            task.actions.append(action_rec)
            if step.action not in task.tools_used:
                task.tools_used.append(step.action)

            self.security.inspect_snapshot_for_injection(after_snap, task_id=task.task_id, correlation_id=task.correlation_id)

            verification = self.validation.validate(
                task.task_id,
                step,
                action_rec,
                before_snap,
                after_snap,
                correlation_id=task.correlation_id,
            )
            task.step_verifications[step.step_id] = verification

            if verification.status == VerificationStatus.SUCCESS:
                step.status = StepStatus.RECOVERED if attempt > 1 else StepStatus.VERIFIED
                self._record_success_memory(task.request, step, after_snap)
                return True

            current_snap = after_snap or before_snap
            recovery_dec = self.recovery.analyze(
                task_id=task.task_id,
                goal=task.request,
                step=step,
                action_record=action_rec,
                verification=verification,
                snapshot=current_snap,
                history=task.actions,
                budget=budget,
                attempt=attempt,
                correlation_id=task.correlation_id,
            )
            task.recoveries.append({"step_id": step.step_id, "attempt": attempt, **recovery_dec.to_dict()})

            if not recovery_dec.should_retry:
                step.status = StepStatus.FAILED
                self._record_failure_memory(task.request, step, recovery_dec.strategy, action_rec.error or verification.summary, current_snap)
                return False

            sig = f"{step.step_id}:{step.action}:{(action_rec.error or verification.summary)[:80]}"
            budget.record_retry(sig)

            for prep in recovery_dec.diagnostics.get("preparatory_actions") or []:
                token.raise_if_cancelled()
                prep_step = PlanStep(
                    step_id=f"{step.step_id}_rec_{attempt}",
                    title=f"Recuperacao ({recovery_dec.strategy})",
                    action=str(prep.get("action") or "wait_for"),
                    parameters=dict(prep.get("parameters") or {}),
                    timeout_s=10.0,
                )
                try:
                    prep_rec, _, _ = self.execution.run_step(
                        task.task_id,
                        prep_step,
                        session_id=session_id,
                        cancel_token=token,
                        budget=budget,
                        correlation_id=task.correlation_id,
                    )
                    task.actions.append(prep_rec)
                    if prep_rec.result.get("session_id"):
                        session_id = str(prep_rec.result["session_id"])
                except Exception as prep_exc:
                    _log.warning(
                        "recovery_preparatory_action_failed",
                        extra={"data": {"task_id": task.task_id, "step_id": prep_step.step_id, "error": str(prep_exc)}},
                    )
                    self.audit(
                        "recovery_prep_failed",
                        {"step_id": prep_step.step_id, "action": prep_step.action, "error": str(prep_exc)},
                        task_id=task.task_id,
                        correlation_id=task.correlation_id,
                        status="warning",
                    )

            if recovery_dec.adjusted_parameters:
                step.parameters.update(recovery_dec.adjusted_parameters)

            if self.memory is not None and current_snap is not None:
                self.memory.record_strategy(
                    app_name=current_snap.app_name,
                    window_title=current_snap.window_title,
                    goal=task.request,
                    strategy=recovery_dec.strategy,
                    succeeded=True,
                    details={"step_id": step.step_id, "reason": recovery_dec.reason},
                )

    def _record_success_memory(self, goal: str, step: PlanStep, snapshot: Any) -> None:
        if self.memory is None or not self.memory.enabled or snapshot is None:
            return
        self.memory.record_strategy(
            app_name=snapshot.app_name,
            window_title=snapshot.window_title,
            goal=goal,
            strategy=f"{step.action}:{step.parameters.get('name') or step.title}",
            succeeded=True,
            details={"action": step.action, "automation_id": step.parameters.get("automation_id", "")},
            preconditions=[f"app:{snapshot.app_name.lower()}"],
        )
        target_name = str(step.parameters.get("name") or "").lower()
        if target_name:
            for el in snapshot.elements:
                if el.name.lower() == target_name:
                    self.memory.record_element(snapshot.app_name, snapshot.window_title, el)
                    break

    def _record_failure_memory(self, goal: str, step: PlanStep, strategy: str, error: str, snapshot: Any) -> None:
        if self.memory is None or not self.memory.enabled or snapshot is None:
            return
        self.memory.record_strategy(
            app_name=snapshot.app_name,
            window_title=snapshot.window_title,
            goal=goal,
            strategy=f"failed:{step.action}:{strategy}",
            succeeded=False,
            details={"error": error[:300]},
            preconditions=[f"app:{snapshot.app_name.lower()}"],
        )

    def get_task(self, task_id: str) -> TaskExecutionRecord | None:
        with self._lock:
            return self._tasks.get(task_id)

    def list_tasks(self, limit: int = 50) -> list[TaskExecutionRecord]:
        with self._lock:
            items = sorted(self._tasks.values(), key=lambda t: t.started_at, reverse=True)
            return items[: max(1, int(limit))]

    def diagnose_task(self, task_id: str) -> dict[str, Any]:
        task = self.get_task(task_id)
        if task is None:
            return {"error": f"Tarefa nao encontrada: {task_id}"}
        return diagnose_task_failure(task)
