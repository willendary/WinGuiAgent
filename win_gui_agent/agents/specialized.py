# -*- coding: utf-8 -*-
"""Six specialized operational agents: Vision, Planning, Security, Execution, Validation, and Recovery."""
from __future__ import annotations

import pathlib
from typing import Any

from win_gui_agent.agents.base import BaseAgent
from win_gui_agent.core.cancellation import CancellationToken, ExecutionBudget
from win_gui_agent.core.contracts import (
    ActionRecord,
    ApprovalRequest,
    OperationClass,
    PlanStep,
    RecoveryDecision,
    TaskPlan,
    UIStateSnapshot,
    VerificationResult,
)
from win_gui_agent.core.events import EventBus
from win_gui_agent.core.observability import AuditLogger
from win_gui_agent.engines.execution import ExecutionEngine
from win_gui_agent.engines.perception import ElementMatch, PerceptionEngine, StateDiff
from win_gui_agent.engines.reasoning import ReasoningEngine
from win_gui_agent.engines.recovery import RecoveryEngine
from win_gui_agent.engines.verification import VerificationEngine
from win_gui_agent.memory.store import SmartMemoryStore
from win_gui_agent.security import ApprovalManager, SecurityPolicy, detect_prompt_injection


class VisionAgent(BaseAgent):
    agent_name = "vision_agent"
    role = "vision"

    def __init__(
        self,
        perception: PerceptionEngine,
        *,
        event_bus: EventBus | None = None,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        super().__init__(event_bus=event_bus, audit_logger=audit_logger)
        self.perception = perception

    def observe(self, session_id: str | None = None, *, force_refresh: bool = False, correlation_id: str = "") -> UIStateSnapshot:
        snap = self.perception.observe(session_id, force_refresh=force_refresh)
        self.emit(
            "vision.observed",
            {
                "app_name": snap.app_name,
                "window_title": snap.window_title,
                "element_count": len(snap.elements),
                "responsive": snap.is_responding,
            },
            correlation_id=correlation_id,
        )
        return snap

    def find_element(self, snapshot: UIStateSnapshot, **query: Any) -> list[ElementMatch]:
        return self.perception.locate_element_adaptive(snapshot, **query)

    def diff(self, before: UIStateSnapshot, after: UIStateSnapshot) -> StateDiff:
        return self.perception.detect_changes(before, after)


class PlanningAgent(BaseAgent):
    agent_name = "planning_agent"
    role = "planning"

    def __init__(
        self,
        reasoning: ReasoningEngine,
        *,
        memory: SmartMemoryStore | None = None,
        event_bus: EventBus | None = None,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        super().__init__(event_bus=event_bus, audit_logger=audit_logger)
        self.reasoning = reasoning
        self.memory = memory

    def create_plan(
        self,
        goal: str,
        *,
        snapshot: UIStateSnapshot | None = None,
        default_save_dir: str | pathlib.Path | None = None,
        task_id: str = "",
        correlation_id: str = "",
    ) -> TaskPlan:
        hints: list[dict[str, Any]] = []
        if self.memory is not None and self.memory.enabled:
            matched = self.memory.search_similar(
                goal,
                app_name=snapshot.app_name if snapshot else None,
                kinds=["strategy_success", "element"],
                snapshot=snapshot,
                limit=5,
            )
            hints = [m.to_dict() for m in matched]

        plan = self.reasoning.build_plan(
            goal,
            snapshot=snapshot,
            memory_hints=hints,
            default_save_dir=default_save_dir,
        )
        self.emit(
            "planning.created",
            {
                "plan_id": plan.plan_id,
                "goal": plan.goal,
                "step_count": len(plan.steps),
                "requires_approval_steps": [s.step_id for s in plan.steps if s.requires_approval],
            },
            correlation_id=correlation_id,
        )
        self.audit(
            "plan_created",
            {"plan_id": plan.plan_id, "steps": len(plan.steps), "planner_source": plan.planner_source},
            task_id=task_id,
            correlation_id=correlation_id,
        )
        return plan


class SecurityAgent(BaseAgent):
    agent_name = "security_agent"
    role = "security"

    def __init__(
        self,
        policy: SecurityPolicy,
        approval_manager: ApprovalManager,
        *,
        event_bus: EventBus | None = None,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        super().__init__(event_bus=event_bus, audit_logger=audit_logger)
        self.policy = policy
        self.approval_manager = approval_manager

    def inspect_snapshot_for_injection(self, snapshot: UIStateSnapshot | None, *, task_id: str = "", correlation_id: str = "") -> list[str]:
        if snapshot is None:
            return []
        hits = detect_prompt_injection(snapshot.ocr_text)
        for el in snapshot.elements:
            for h in detect_prompt_injection(f"{el.name} {el.value}"):
                if h not in hits:
                    hits.append(h)
        if hits:
            self.emit("security.prompt_injection_detected", {"rules": hits, "window": snapshot.window_title}, correlation_id=correlation_id)
            self.audit("prompt_injection_detected", {"rules": hits, "window": snapshot.window_title}, task_id=task_id, correlation_id=correlation_id, status="warning")
        return hits

    def evaluate_step(
        self,
        task_id: str,
        step: PlanStep,
        *,
        correlation_id: str = "",
    ) -> tuple[bool, OperationClass, str, ApprovalRequest | None]:
        needs_approval, op_class, reason = self.policy.requires_human_approval(
            step.action,
            {**step.parameters, "description": f"{step.title} {step.risk_reason}"},
        )
        step.operation_class = op_class
        if needs_approval:
            step.requires_approval = True
            req = self.approval_manager.request_approval(
                task_id=task_id,
                step_id=step.step_id,
                action=step.action,
                params=step.parameters,
                operation_class=op_class,
                reason=reason,
            )
            self.emit("security.approval_requested", req.to_dict(), correlation_id=correlation_id)
            self.audit("approval_requested", req.to_dict(), task_id=task_id, correlation_id=correlation_id, status="warning")
            return True, op_class, reason, req
        return False, op_class, reason, None


class ExecutionAgent(BaseAgent):
    agent_name = "execution_agent"
    role = "execution"

    def __init__(
        self,
        execution: ExecutionEngine,
        *,
        event_bus: EventBus | None = None,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        super().__init__(event_bus=event_bus, audit_logger=audit_logger)
        self.execution = execution

    def run_step(
        self,
        task_id: str,
        step: PlanStep,
        *,
        session_id: str | None = None,
        cancel_token: CancellationToken | None = None,
        budget: ExecutionBudget | None = None,
        approval_id: str = "",
        approval_token: str = "",
        attempt: int = 1,
        correlation_id: str = "",
    ) -> tuple[ActionRecord, UIStateSnapshot | None, UIStateSnapshot | None]:
        self.emit("execution.step_started", {"step_id": step.step_id, "action": step.action}, correlation_id=correlation_id)
        rec, before, after = self.execution.execute_step(
            task_id,
            step,
            session_id=session_id,
            cancel_token=cancel_token,
            budget=budget,
            approval_id=approval_id,
            approval_token=approval_token,
            attempt=attempt,
        )
        self.emit(
            "execution.step_finished",
            {"step_id": step.step_id, "status": str(rec.status), "duration_ms": round(rec.duration_ms, 1), "error": rec.error},
            correlation_id=correlation_id,
        )
        self.audit("step_executed", rec.to_dict(), task_id=task_id, correlation_id=correlation_id, status="error" if rec.error else "ok")
        return rec, before, after


class ValidationAgent(BaseAgent):
    agent_name = "validation_agent"
    role = "validation"

    def __init__(
        self,
        verification: VerificationEngine,
        *,
        event_bus: EventBus | None = None,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        super().__init__(event_bus=event_bus, audit_logger=audit_logger)
        self.verification = verification

    def validate(
        self,
        task_id: str,
        step: PlanStep,
        action_record: ActionRecord,
        before: UIStateSnapshot | None,
        after: UIStateSnapshot | None,
        *,
        correlation_id: str = "",
    ) -> VerificationResult:
        result = self.verification.verify_step(step, action_record, before, after)
        self.emit(
            "validation.completed",
            {"step_id": step.step_id, "status": str(result.status), "confidence": result.confidence, "summary": result.summary},
            correlation_id=correlation_id,
        )
        self.audit("step_validated", {"step_id": step.step_id, **result.to_dict()}, task_id=task_id, correlation_id=correlation_id)
        return result


class RecoveryAgent(BaseAgent):
    agent_name = "recovery_agent"
    role = "recovery"

    def __init__(
        self,
        recovery: RecoveryEngine,
        *,
        memory: SmartMemoryStore | None = None,
        event_bus: EventBus | None = None,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        super().__init__(event_bus=event_bus, audit_logger=audit_logger)
        self.recovery = recovery
        self.memory = memory

    def analyze(
        self,
        *,
        task_id: str,
        goal: str,
        step: PlanStep,
        action_record: ActionRecord,
        verification: VerificationResult,
        snapshot: UIStateSnapshot | None,
        history: list[ActionRecord],
        budget: ExecutionBudget,
        attempt: int = 1,
        correlation_id: str = "",
    ) -> RecoveryDecision:
        hints: list[dict[str, Any]] = []
        if self.memory is not None and self.memory.enabled and snapshot is not None:
            matched = self.memory.search_similar(
                f"{step.title} {step.parameters.get('name', '')}",
                app_name=snapshot.app_name,
                kinds=["element", "strategy_success"],
                snapshot=snapshot,
                limit=5,
            )
            hints = [m.payload for m in matched]

        decision = self.recovery.decide_recovery(
            goal=goal,
            step=step,
            action_record=action_record,
            verification=verification,
            snapshot=snapshot,
            history=history,
            budget=budget,
            attempt=attempt,
            memory_hints=hints,
        )
        self.emit("recovery.decided", {"step_id": step.step_id, **decision.to_dict()}, correlation_id=correlation_id)
        self.audit("recovery_decided", {"step_id": step.step_id, **decision.to_dict()}, task_id=task_id, correlation_id=correlation_id, status="warning")
        return decision
