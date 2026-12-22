# -*- coding: utf-8 -*-
"""Recovery Engine: failure diagnosis, loop prevention, step validity checking, and controlled recovery strategies."""
from __future__ import annotations

from typing import Any

from win_gui_agent.ai.context import ContextEngineer
from win_gui_agent.ai.providers import ProviderRouter
from win_gui_agent.core.cancellation import ExecutionBudget
from win_gui_agent.core.contracts import (
    ActionRecord,
    PlanStep,
    RecoveryDecision,
    UIStateSnapshot,
    VerificationResult,
)
from win_gui_agent.engines.perception import PerceptionEngine


class RecoveryEngine:
    """Performs bounded, diagnostic, non-blind failure recovery when steps fail or fail verification."""

    def __init__(
        self,
        perception: PerceptionEngine,
        *,
        provider_router: ProviderRouter | None = None,
        context_engineer: ContextEngineer | None = None,
    ) -> None:
        self.perception = perception
        self.provider_router = provider_router or ProviderRouter()
        self.context_engineer = context_engineer or ContextEngineer()

    def decide_recovery(
        self,
        *,
        goal: str,
        step: PlanStep,
        action_record: ActionRecord,
        verification: VerificationResult,
        snapshot: UIStateSnapshot | None,
        history: list[ActionRecord],
        budget: ExecutionBudget,
        attempt: int = 1,
        memory_hints: list[dict[str, Any]] | None = None,
    ) -> RecoveryDecision:
        err = (action_record.error or verification.summary or "").lower()

        if not action_record.recoverable:
            return RecoveryDecision(
                should_retry=False,
                strategy="abort",
                reason="Falha nao recuperavel (bloqueio de seguranca, aprovacao negada ou cancelamento).",
            )
        if any(k in err for k in ("politica de seguranca", "aprovacao humana", "cancelad", "policy", "approval")):
            return RecoveryDecision(
                should_retry=False,
                strategy="abort",
                reason="Operacao bloqueada por politica de seguranca ou falta de aprovacao humana.",
            )
        if "crash" in err or (snapshot is not None and snapshot.metadata.get("crashed")):
            return RecoveryDecision(
                should_retry=False,
                strategy="abort",
                reason="Aplicacao alvo sofreu crash; abortando para evitar corrupcao ou loop.",
            )

        if attempt > step.max_retries or budget.retries_used >= budget.max_total_retries:
            return RecoveryDecision(
                should_retry=False,
                strategy="abort",
                reason=(
                    f"Limite de tentativas atingido (tentativa={attempt}, max_step={step.max_retries}, "
                    f"total={budget.retries_used}/{budget.max_total_retries})."
                ),
            )

        sig = f"{step.step_id}:{step.action}:{err[:80]}"
        if budget.would_loop(sig):
            return RecoveryDecision(
                should_retry=False,
                strategy="abort",
                reason="Loop de falha identica detectado; abortando repeticao cega.",
            )

        if snapshot is not None:
            if snapshot.dialogs and step.action not in ("dismiss_dialog", "save_file"):
                dlg_title = str(snapshot.dialogs[0].get("title") or "")
                return RecoveryDecision(
                    should_retry=True,
                    strategy="dismiss_dialog",
                    reason=f"Dialogo inesperado '{dlg_title}' detectado; dispensando antes de retomar.",
                    diagnostics={"preparatory_actions": [{"action": "dismiss_dialog", "parameters": {"dialog": dlg_title}}]},
                )

            if not snapshot.is_responding or "travada" in err or "nao responsiva" in err:
                if attempt >= 2:
                    return RecoveryDecision(
                        should_retry=False,
                        strategy="abort",
                        reason="Janela permanece travada/nao responsiva apos espera controlada.",
                    )
                return RecoveryDecision(
                    should_retry=True,
                    strategy="wait_and_retry",
                    reason="Janela temporariamente nao responsiva; aguardando estabilizacao.",
                    wait_before_retry_s=0.1,
                    diagnostics={"preparatory_actions": [{"action": "wait_for", "parameters": {"seconds": 0.05}}]},
                )

            if not snapshot.is_focused:
                return RecoveryDecision(
                    should_retry=True,
                    strategy="refocus",
                    reason="Janela perdeu foco; reativando foco antes de repetir etapa.",
                    diagnostics={"preparatory_actions": [{"action": "focus", "parameters": {"session_id": snapshot.session_id}}]},
                )

            if "elemento nao encontrado" in err or "element" in err:
                relocated = self._try_adaptive_relocate(step, snapshot, memory_hints=memory_hints)
                if relocated is not None:
                    return RecoveryDecision(
                        should_retry=True,
                        strategy="relocate_adaptive",
                        reason=f"Elemento renomeado ou movido; realocado para '{relocated.get('name') or relocated.get('element_id')}'.",
                        adjusted_parameters=relocated,
                    )

        if "nenhuma janela" in err or "window" in err or "sessao" in err:
            app_hint = str(step.parameters.get("app") or (snapshot.app_name if snapshot else "") or "")
            if app_hint and attempt < 2:
                return RecoveryDecision(
                    should_retry=True,
                    strategy="reopen_app",
                    reason=f"Janela indisponivel; tentando reabrir/ativar '{app_hint}'.",
                    diagnostics={"preparatory_actions": [{"action": "open_app", "parameters": {"app": app_hint}}]},
                )

        if self.provider_router.has_ai("planning"):
            ai_dec = self._consult_ai_recovery(goal, step, action_record.error or verification.summary, snapshot, history)
            if ai_dec is not None:
                return ai_dec

        if ("timeout" in err or "tempo limite" in err) and attempt < 2:
            return RecoveryDecision(
                should_retry=True,
                strategy="wait_and_retry",
                reason="Timeout transitorio; realizando nova tentativa controlada.",
                wait_before_retry_s=0.1,
                diagnostics={"preparatory_actions": [{"action": "wait_for", "parameters": {"seconds": 0.05}}]},
            )

        return RecoveryDecision(
            should_retry=False,
            strategy="abort",
            reason=f"Nenhuma estrategia segura de recuperacao aplicavel para: {action_record.error or verification.summary}",
        )

    def _try_adaptive_relocate(
        self,
        step: PlanStep,
        snapshot: UIStateSnapshot,
        *,
        memory_hints: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        matches = self.perception.locate_element_adaptive(
            snapshot,
            name=str(step.parameters.get("name") or step.parameters.get("target") or ""),
            automation_id=str(step.parameters.get("automation_id") or ""),
            control_type=str(step.parameters.get("control_type") or ""),
        )
        if matches:
            best = matches[0].element
            new_params = dict(step.parameters)
            new_params["element_id"] = best.element_id
            new_params["name"] = best.name
            if best.automation_id:
                new_params["automation_id"] = best.automation_id
            return new_params

        wanted_type = str(step.parameters.get("control_type") or "")
        if not wanted_type and step.action in ("type", "type_text", "set_value"):
            wanted_type = "Edit"
        if wanted_type:
            type_matches = self.perception.locate_element_adaptive(
                snapshot,
                control_type=wanted_type,
                use_ai_fallback=False,
            )
            if len(type_matches) == 1:
                best = type_matches[0].element
                new_params = dict(step.parameters)
                new_params["element_id"] = best.element_id
                new_params["name"] = best.name
                return new_params

        for hint in memory_hints or []:
            alt_aid = str(hint.get("automation_id") or "")
            if alt_aid:
                m2 = self.perception.locate_element_adaptive(snapshot, automation_id=alt_aid, use_ai_fallback=False)
                if m2:
                    new_params = dict(step.parameters)
                    new_params["element_id"] = m2[0].element.element_id
                    new_params["name"] = m2[0].element.name
                    new_params["automation_id"] = alt_aid
                    return new_params
        return None

    def _consult_ai_recovery(
        self,
        goal: str,
        step: PlanStep,
        error: str,
        snapshot: UIStateSnapshot | None,
        history: list[ActionRecord],
    ) -> RecoveryDecision | None:
        prov = self.provider_router.get("planning")
        ctx = self.context_engineer.build_recovery_context(
            goal=goal,
            failed_step=step,
            error=error,
            snapshot=snapshot,
            history=history,
        )
        try:
            resp = prov.generate_structured(ctx.user_prompt, system_prompt=ctx.system_prompt)
            self.provider_router.record_usage(resp.usage)
            data = resp.structured if isinstance(resp.structured, dict) else {}
            if data.get("should_abort") or str(data.get("strategy") or "abort") == "abort":
                return RecoveryDecision(
                    should_retry=False,
                    strategy="abort",
                    reason=str(data.get("reason") or "IA recomendou abortar com seguranca."),
                )
            mod = data.get("modified_params")
            return RecoveryDecision(
                should_retry=True,
                strategy=str(data.get("strategy") or "wait_and_retry"),
                reason=str(data.get("reason") or "Estrategia sugerida pelo agente de recuperacao."),
                adjusted_parameters=dict(mod) if isinstance(mod, dict) else {},
            )
        except Exception:
            return None
