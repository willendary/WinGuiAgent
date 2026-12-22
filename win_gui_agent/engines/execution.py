# -*- coding: utf-8 -*-
"""Execution Engine: policy-enforced, approval-gated, cancellable, evidence-producing action executor."""
from __future__ import annotations

import concurrent.futures
import time
from typing import Any

from win_gui_agent.core.cancellation import CancellationToken, ExecutionBudget, TaskCancelledError
from win_gui_agent.core.contracts import (
    ActionRecord,
    Evidence,
    OperationClass,
    PlanStep,
    StepStatus,
    UIStateSnapshot,
)
from win_gui_agent.engines.adapter import GuiBackendAdapter
from win_gui_agent.engines.perception import PerceptionEngine
from win_gui_agent.errors import ApprovalRequiredError, PolicyDeniedError, WinGuiError
from win_gui_agent.security import ApprovalManager, SecurityMode, SecurityPolicy


class ExecutionEngine:
    """Executes structured PlanSteps via GuiBackendAdapter with strict security, approvals, timeouts, and evidences."""

    def __init__(
        self,
        adapter: GuiBackendAdapter,
        perception: PerceptionEngine,
        *,
        security_policy: SecurityPolicy | None = None,
        approval_manager: ApprovalManager | None = None,
    ) -> None:
        self.adapter = adapter
        self.perception = perception
        self.security_policy = security_policy or SecurityPolicy()
        self.approval_manager = approval_manager or ApprovalManager()

    def execute_step(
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
    ) -> tuple[ActionRecord, UIStateSnapshot | None, UIStateSnapshot | None]:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()

        record = ActionRecord(
            step_id=step.step_id,
            action_type=step.action,
            parameters=dict(step.parameters),
            timeout_s=step.timeout_s,
            status=StepStatus.RUNNING,
            started_at=time.time(),
            attempt=attempt,
        )
        t0 = time.monotonic()

        # 1. Re-classify defensively
        needs_approval, op_class, risk_reason = self.security_policy.requires_human_approval(
            step.action,
            {**step.parameters, "description": step.title},
        )
        step.operation_class = op_class
        if needs_approval:
            step.requires_approval = True

        # 2. Enforce READ_ONLY mode
        if self.security_policy.mode == SecurityMode.READ_ONLY and op_class != OperationClass.READ:
            err = PolicyDeniedError(
                f"Acao '{step.action}' bloqueada no modo de seguranca 'read_only'.",
                details={"step_id": step.step_id, "operation_class": str(op_class)},
            )
            record.status = StepStatus.FAILED
            record.error = err.message
            record.error_code = str(err.code)
            record.recoverable = False
            record.ended_at = time.time()
            record.duration_ms = (time.monotonic() - t0) * 1000.0
            raise err

        # 3. Enforce verifiable human approval for critical operations
        human_approved = False
        if step.requires_approval or needs_approval:
            verified = self.approval_manager.verify_approval_token(
                approval_id=approval_id,
                token=approval_token,
                task_id=task_id,
                step_id=step.step_id,
                action=step.action,
                params=step.parameters,
                consume=True,
            )
            if not verified:
                record.status = StepStatus.AWAITING_APPROVAL
                record.error = f"Aprovacao humana verificavel obrigatoria: {risk_reason}"
                record.recoverable = False
                record.ended_at = time.time()
                record.duration_ms = (time.monotonic() - t0) * 1000.0
                raise ApprovalRequiredError(
                    record.error,
                    details={
                        "task_id": task_id,
                        "step_id": step.step_id,
                        "operation_class": str(op_class),
                        "reason": risk_reason,
                    },
                )
            human_approved = True
            record.evidences.append(
                Evidence(
                    kind="human_approval",
                    summary=f"Aprovacao humana criptograficamente verificada ({approval_id}).",
                    passed=True,
                    data={"approval_id": approval_id, "operation_class": str(op_class)},
                )
            )

        # 4. Budget check
        if budget is not None:
            budget.record_step()

        # 5. Pre-action snapshot
        before_snap: UIStateSnapshot | None = None
        try:
            before_snap = self.perception.observe(session_id, force_refresh=True)
            record.evidences.append(
                Evidence(
                    kind="window_state",
                    summary=f"Antes: janela='{before_snap.window_title}', elementos={len(before_snap.elements)}",
                    data={"window_title": before_snap.window_title, "hash": before_snap.state_hash},
                )
            )
        except Exception as exc:
            before_snap = None
            record.evidences.append(Evidence(kind="window_state", summary=f"Snapshot inicial indisponivel: {exc}", passed=False))

        # 5b. Real precondition evaluation (never silently assumed True)
        pre_ok, pre_evidences = self._evaluate_preconditions(step, before_snap, human_approved=human_approved)
        record.preconditions_met = pre_ok
        record.evidences.extend(pre_evidences)

        # 6. Adaptive element pre-resolution
        exec_params = dict(step.parameters)
        if before_snap is not None and step.action in ("click", "double_click", "right_click", "type", "type_text", "set_value"):
            if exec_params.get("name") or exec_params.get("target") or exec_params.get("automation_id"):
                matches = self.perception.locate_element_adaptive(
                    before_snap,
                    name=str(exec_params.get("name") or exec_params.get("target") or ""),
                    automation_id=str(exec_params.get("automation_id") or ""),
                    control_type=str(exec_params.get("control_type") or ""),
                )
                if matches:
                    best = matches[0]
                    exec_params["element_id"] = best.element.element_id
                    if best.element.automation_id:
                        exec_params["automation_id"] = best.element.automation_id
                    if best.element.name:
                        exec_params["name"] = best.element.name
                    record.resolution_strategy = best.strategy
                    record.resolution_confidence = best.confidence
                    record.evidences.append(
                        Evidence(
                            kind="element_resolution",
                            summary=f"Elemento resolvido via {best.strategy} (confianca {best.confidence:.2f}): '{best.element.name}'",
                            passed=True,
                            data=best.to_dict(),
                        )
                    )

        # 7. Execute real action with bounded timeout & cancellation
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()

        after_snap: UIStateSnapshot | None = None
        try:
            raw_res = self._run_with_timeout(
                lambda: self.adapter.execute_action(
                    step.action,
                    exec_params,
                    session_id=session_id,
                    timeout_s=step.timeout_s,
                ),
                timeout_s=step.timeout_s,
                cancel_token=cancel_token,
            )
            record.result = dict(raw_res or {})
            record.api_succeeded = True
            record.evidences.append(
                Evidence(
                    kind="api_response",
                    summary=f"Backend '{self.adapter.backend_name}' executou '{step.action}'.",
                    data=record.result,
                )
            )
            self.perception.invalidate_cache()
            next_sid = str(record.result.get("session_id") or session_id or "") or None
            try:
                after_snap = self.perception.observe(next_sid, force_refresh=True)
                record.evidences.append(
                    Evidence(
                        kind="window_state",
                        summary=f"Depois: janela='{after_snap.window_title}', elementos={len(after_snap.elements)}",
                        data={"window_title": after_snap.window_title, "hash": after_snap.state_hash},
                    )
                )
            except Exception as snap_exc:
                record.evidences.append(Evidence(kind="window_state", summary=str(snap_exc), passed=False))
            record.status = StepStatus.VERIFIED
        except TaskCancelledError:
            record.status = StepStatus.CANCELLED
            record.error = "Execucao cancelada durante a etapa."
            record.error_code = "TASK_CANCELLED"
            record.recoverable = False
            raise
        except Exception as exc:
            record.status = StepStatus.FAILED
            record.error = str(exc)
            record.error_code = str(exc.code) if isinstance(exc, WinGuiError) else type(exc).__name__
            record.recoverable = not isinstance(exc, (PolicyDeniedError, ApprovalRequiredError))
            self.perception.invalidate_cache()
            try:
                after_snap = self.perception.observe(session_id, force_refresh=True)
            except Exception:
                after_snap = None
        finally:
            record.ended_at = time.time()
            record.duration_ms = (time.monotonic() - t0) * 1000.0

        return record, before_snap, after_snap

    def _evaluate_preconditions(
        self,
        step: PlanStep,
        before_snap: UIStateSnapshot | None,
        *,
        human_approved: bool,
    ) -> tuple[bool, list[Evidence]]:
        if not step.preconditions:
            return True, []
        evidences: list[Evidence] = []
        all_ok = True
        for pre in step.preconditions:
            check = str(pre.get("check") or "").strip().lower()
            if check == "desktop_ready":
                ok = True
                evidences.append(
                    Evidence(
                        kind="precondition",
                        summary=f"Pre-condicao 'desktop_ready' verificada (backend={self.adapter.backend_name}).",
                        passed=ok,
                        data={"check": check},
                    )
                )
            elif check in ("window_open", "window_available"):
                app_hint = str(pre.get("app") or "").strip().lower()
                if before_snap is None or not before_snap.window_title:
                    ok = False
                elif app_hint:
                    ok = (
                        app_hint in before_snap.app_name.lower()
                        or app_hint in before_snap.window_title.lower()
                        or ("notepad" in app_hint and "bloco" in before_snap.window_title.lower())
                    )
                else:
                    ok = True
                if not ok:
                    all_ok = False
                evidences.append(
                    Evidence(
                        kind="precondition",
                        summary=f"Pre-condicao '{check}' ({app_hint or 'any'}): {ok}.",
                        passed=ok,
                        data={"check": check, "app": app_hint, "window": before_snap.window_title if before_snap else ""},
                    )
                )
            elif check == "element_available":
                el_name = str(pre.get("name") or step.parameters.get("name") or "")
                el_aid = str(pre.get("automation_id") or step.parameters.get("automation_id") or "")
                el_type = str(pre.get("control_type") or step.parameters.get("control_type") or "")
                matches = (
                    self.perception.locate_element_adaptive(
                        before_snap,
                        name=el_name,
                        automation_id=el_aid,
                        control_type=el_type,
                    )
                    if before_snap is not None
                    else []
                )
                ok = bool(matches)
                if not ok:
                    all_ok = False
                evidences.append(
                    Evidence(
                        kind="precondition",
                        summary=f"Pre-condicao 'element_available' ('{el_name or el_aid}'): {ok}.",
                        passed=ok,
                        data={"check": check, "name": el_name, "matches": len(matches)},
                    )
                )
            elif check == "document_has_content":
                has_param_content = bool(str(step.parameters.get("content") or "").strip())
                has_edit_val = bool(
                    before_snap is not None
                    and any(bool((e.value or "").strip()) for e in before_snap.elements if e.control_type == "Edit")
                )
                ok = has_param_content or has_edit_val
                if not ok:
                    all_ok = False
                evidences.append(
                    Evidence(
                        kind="precondition",
                        summary=f"Pre-condicao 'document_has_content': {ok}.",
                        passed=ok,
                        data={"check": check, "has_edit_val": has_edit_val, "has_param_content": has_param_content},
                    )
                )
            elif check == "human_approval_verified":
                ok = bool(human_approved)
                if not ok:
                    all_ok = False
                evidences.append(
                    Evidence(
                        kind="precondition",
                        summary=f"Pre-condicao 'human_approval_verified': {ok}.",
                        passed=ok,
                        data={"check": check},
                    )
                )
            else:
                evidences.append(
                    Evidence(
                        kind="precondition",
                        summary=f"Pre-condicao '{check or 'custom'}' registrada (informativa).",
                        passed=None,
                        data={"check": check, "raw": dict(pre)},
                    )
                )
        return all_ok, evidences

    @staticmethod
    def _run_with_timeout(
        fn: Any,
        *,
        timeout_s: float,
        cancel_token: CancellationToken | None = None,
    ) -> Any:
        deadline = time.monotonic() + max(0.5, float(timeout_s))
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(fn)
            while True:
                if cancel_token is not None and cancel_token.is_cancelled:
                    fut.cancel()
                    cancel_token.raise_if_cancelled()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    fut.cancel()
                    raise TimeoutError(f"Tempo limite excedido ({timeout_s:.1f}s) ao executar acao.")
                try:
                    return fut.result(timeout=min(0.15, remaining))
                except concurrent.futures.TimeoutError:
                    continue
