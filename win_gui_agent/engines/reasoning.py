# -*- coding: utf-8 -*-
"""Reasoning Engine: converts natural-language instructions into structured, validated, risk-classified TaskPlans."""
from __future__ import annotations

import pathlib
import re
from typing import Any

from win_gui_agent.ai.context import ContextEngineer
from win_gui_agent.ai.providers import ProviderRouter
from win_gui_agent.core.contracts import OperationClass, PlanStep, TaskPlan, UIStateSnapshot
from win_gui_agent.security import SecurityPolicy

_PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["goal", "steps"],
    "properties": {
        "goal": {"type": "string"},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["step_id", "title", "action", "parameters", "expected_result", "validation_criteria"],
                "properties": {
                    "step_id": {"type": "string"},
                    "title": {"type": "string"},
                    "action": {"type": "string"},
                    "parameters": {"type": "object"},
                    "depends_on": {"type": "array", "items": {"type": "string"}},
                    "preconditions": {"type": "array", "items": {"type": "object"}},
                    "expected_result": {"type": "string"},
                    "validation_criteria": {"type": "array", "items": {"type": "object"}},
                    "risk_reason": {"type": "string"},
                    "timeout_s": {"type": "number"},
                },
            },
        },
    },
}


def _extract_quoted_or_path(goal: str, default_name: str = "relatorio.txt") -> str:
    m_path = re.search(r"([A-Za-z]:\\[^\s\"']+|/[^\s\"']+\.[a-zA-Z0-9]{1,5})", goal)
    if m_path:
        return m_path.group(1)
    m_fname = re.search(r"([\w\-]+\.(?:txt|md|csv|json|log))", goal, re.IGNORECASE)
    if m_fname:
        return m_fname.group(1)
    return default_name


class ReasoningEngine:
    """Produces structured, validated TaskPlans using an AI provider when configured or deterministic planning offline."""

    def __init__(
        self,
        *,
        provider_router: ProviderRouter | None = None,
        context_engineer: ContextEngineer | None = None,
        security_policy: SecurityPolicy | None = None,
    ) -> None:
        self.provider_router = provider_router or ProviderRouter()
        self.context_engineer = context_engineer or ContextEngineer()
        self.security_policy = security_policy or SecurityPolicy()

    def build_plan(
        self,
        goal: str,
        *,
        snapshot: UIStateSnapshot | None = None,
        memory_hints: list[dict[str, Any]] | None = None,
        default_save_dir: str | pathlib.Path | None = None,
    ) -> TaskPlan:
        clean_goal = (goal or "").strip()
        if not clean_goal:
            raise ValueError("O objetivo da tarefa nao pode ser vazio.")

        plan: TaskPlan | None = None
        if self.provider_router.has_ai("planning"):
            plan = self._plan_with_ai(clean_goal, snapshot=snapshot, memory_hints=memory_hints)

        if plan is None:
            plan = self._plan_deterministic(clean_goal, snapshot=snapshot, default_save_dir=default_save_dir)

        self._apply_security_classification(plan)
        errors = plan.validate()
        if errors:
            raise ValueError("Plano invalido: " + "; ".join(errors))
        return plan

    def _plan_with_ai(
        self,
        goal: str,
        *,
        snapshot: UIStateSnapshot | None,
        memory_hints: list[dict[str, Any]] | None,
    ) -> TaskPlan | None:
        prov = self.provider_router.get("planning")
        ctx = self.context_engineer.build_planning_context(
            goal=goal,
            snapshot=snapshot,
            memory_hints=memory_hints,
        )
        resp = prov.generate_structured(
            ctx.user_prompt,
            schema=_PLAN_JSON_SCHEMA,
            system_prompt=ctx.system_prompt,
        )
        self.provider_router.record_usage(resp.usage)
        data = resp.structured
        if not isinstance(data, dict) or not isinstance(data.get("steps"), list) or not data["steps"]:
            return None

        steps: list[PlanStep] = []
        for idx, raw in enumerate(data["steps"], start=1):
            if not isinstance(raw, dict):
                continue
            sid = str(raw.get("step_id") or f"step_{idx}")
            action = str(raw.get("action") or raw.get("action_type") or "observe").strip().lower()
            params = dict(raw.get("parameters") or raw.get("params") or {})
            vc_raw = raw.get("validation_criteria") or [{"kind": "state_changed"}]
            vc: list[dict[str, Any]] = [
                c if isinstance(c, dict) else {"kind": str(c)} for c in vc_raw
            ]
            pre_raw = raw.get("preconditions") or []
            pre: list[dict[str, Any]] = [
                p if isinstance(p, dict) else {"check": str(p)} for p in pre_raw
            ]
            steps.append(
                PlanStep(
                    step_id=sid,
                    title=str(raw.get("title") or f"Etapa {idx}: {action}"),
                    action=action,
                    parameters=params,
                    depends_on=[str(d) for d in (raw.get("depends_on") or [])],
                    preconditions=pre,
                    expected_result=str(raw.get("expected_result") or raw.get("expected_outcome") or "Estado atualizado."),
                    validation_criteria=vc,
                    risk_reason=str(raw.get("risk_reason") or ""),
                    timeout_s=max(2.0, float(raw.get("timeout_s") or 30.0)),
                )
            )
        if not steps:
            return None
        return TaskPlan(
            goal=goal,
            steps=steps,
            planner_source=f"ai:{prov.provider_name}:{prov.model}",
            metadata={"injection_warnings": ctx.injection_warnings, "tokens": resp.usage.to_dict()},
        )

    def _plan_deterministic(
        self,
        goal: str,
        *,
        snapshot: UIStateSnapshot | None,
        default_save_dir: str | pathlib.Path | None = None,
    ) -> TaskPlan:
        low = goal.lower()
        steps: list[PlanStep] = []

        # Scenario 1: Destructive deletion (triggers verifiable human approval gate)
        if any(kw in low for kw in ("excluir", "deletar", "delete", "apagar", "remover arquivo", "formatar")):
            if any(kw in low for kw in ("arquivo", "file", ".txt", ".csv", ".log")):
                target_file = _extract_quoted_or_path(goal, "temporario.txt")
                if default_save_dir and not pathlib.Path(target_file).is_absolute():
                    target_file = str(pathlib.Path(default_save_dir) / target_file)
                steps.append(
                    PlanStep(
                        step_id="step_1",
                        title=f"Excluir arquivo {pathlib.Path(target_file).name}",
                        action="delete_file",
                        parameters={"file_path": target_file},
                        preconditions=[{"check": "human_approval_verified"}],
                        expected_result=f"Arquivo {target_file} removido apos aprovacao humana explicita.",
                        validation_criteria=[{"kind": "file_not_exists", "path": target_file}],
                        risk_reason="Operacao destrutiva irreversivel — requer aprovacao humana explicita.",
                    )
                )
            else:
                steps.append(
                    PlanStep(
                        step_id="step_1",
                        title="Acionar exclusao do registro selecionado",
                        action="click",
                        parameters={"name": "Excluir Registro"},
                        preconditions=[{"check": "window_available"}, {"check": "human_approval_verified"}],
                        expected_result="Registro excluido somente apos autorizacao humana.",
                        validation_criteria=[{"kind": "state_changed"}],
                        risk_reason="Botao destrutivo detectado — exige aprovacao humana.",
                    )
                )
            return TaskPlan(goal=goal, target_app="filesystem", steps=steps, planner_source="deterministic")

        # Scenario 2: Privileged / shell command (must require explicit human approval)
        if any(kw in low for kw in ("powershell", "cmd", "registro", "regedit", "instalar", "desinstalar", "shell")):
            steps.append(
                PlanStep(
                    step_id="step_1",
                    title="Executar operacao privilegiada de sistema",
                    action="run_command",
                    parameters={"command": goal},
                    preconditions=[{"check": "human_approval_verified"}],
                    expected_result="Operacao de sistema executada somente apos aprovacao humana.",
                    validation_criteria=[{"kind": "command_completed"}],
                    risk_reason="Operacao privilegiada de sistema.",
                )
            )
            return TaskPlan(goal=goal, target_app="system", steps=steps, planner_source="deterministic")

        # Scenario 2b: ERP Financeiro multi-step workflow (open/focus -> Novo Lancamento -> Descricao -> OK)
        if any(kw in low for kw in ("erp", "lancamento", "lançamento")) and not any(
            kw in low for kw in ("bloco de notas", "notepad")
        ):
            desc_match = re.search(r"[\"']([^\"']{2,})[\"']", goal)
            desc_text = desc_match.group(1) if desc_match else "Lancamento financeiro automatizado"
            steps = [
                PlanStep(
                    step_id="step_1",
                    title="Abrir ou ativar o ERP Financeiro",
                    action="open_app",
                    parameters={"app": "erp_financeiro"},
                    preconditions=[{"check": "desktop_ready"}],
                    expected_result="Janela do ERP Financeiro disponivel e responsiva.",
                    validation_criteria=[
                        {"kind": "window_title_contains", "value": "ERP"},
                        {"kind": "window_responsive"},
                    ],
                ),
                PlanStep(
                    step_id="step_2",
                    title="Abrir formulario Novo Lancamento",
                    action="click",
                    parameters={"name": "Novo Lancamento", "automation_id": "BtnNewEntry", "control_type": "Button"},
                    depends_on=["step_1"],
                    preconditions=[{"check": "window_open", "app": "erp"}],
                    expected_result="Dialogo 'Novo Lancamento' aberto.",
                    validation_criteria=[{"kind": "dialog_open", "value": "Novo Lancamento"}],
                ),
                PlanStep(
                    step_id="step_3",
                    title="Preencher descricao do lancamento",
                    action="type_text",
                    parameters={"name": "Descricao", "automation_id": "EntryDesc", "text": desc_text, "clear_first": True},
                    depends_on=["step_2"],
                    preconditions=[{"check": "element_available", "name": "Descricao"}],
                    expected_result="Campo Descricao preenchido com o texto informado.",
                    validation_criteria=[{"kind": "field_contains", "value": desc_text[:32]}],
                ),
                PlanStep(
                    step_id="step_4",
                    title="Confirmar novo lancamento (OK)",
                    action="click",
                    parameters={"name": "OK", "automation_id": "DialogOk", "control_type": "Button"},
                    depends_on=["step_3"],
                    preconditions=[{"check": "element_available", "name": "OK"}],
                    expected_result="Dialogo de lancamento confirmado e fechado.",
                    validation_criteria=[{"kind": "dialog_closed"}],
                ),
            ]
            return TaskPlan(goal=goal, target_app="erp_financeiro.exe", steps=steps, planner_source="deterministic")

        # Scenario 3: Notepad report creation & real disk save
        if any(kw in low for kw in ("bloco de notas", "notepad", "relatorio", "relatório", "escreva", "write")):
            fname = _extract_quoted_or_path(goal, "relatorio.txt")
            if default_save_dir and not pathlib.Path(fname).is_absolute():
                save_path = str(pathlib.Path(default_save_dir) / fname)
            else:
                save_path = fname

            content_match = re.search(r"[\"']([^\"']{3,})[\"']", goal)
            content = content_match.group(1) if content_match else f"Relatorio gerado automaticamente pelo WinGuiAgent.\nObjetivo: {goal}"

            steps = [
                PlanStep(
                    step_id="step_1",
                    title="Abrir ou ativar o Bloco de Notas",
                    action="open_app",
                    parameters={"app": "notepad"},
                    preconditions=[{"check": "desktop_ready"}],
                    expected_result="Janela do Bloco de Notas disponivel e responsiva.",
                    validation_criteria=[
                        {"kind": "window_title_contains", "value": "Bloco de Notas"},
                        {"kind": "window_responsive"},
                    ],
                ),
                PlanStep(
                    step_id="step_2",
                    title="Garantir foco na janela do Bloco de Notas",
                    action="focus",
                    parameters={"app": "notepad"},
                    depends_on=["step_1"],
                    preconditions=[{"check": "window_open", "app": "notepad"}],
                    expected_result="Janela do Bloco de Notas em foco.",
                    validation_criteria=[{"kind": "window_responsive"}],
                ),
                PlanStep(
                    step_id="step_3",
                    title="Inserir conteudo no editor de texto",
                    action="type_text",
                    parameters={"name": "Editor de Texto", "control_type": "Edit", "text": content, "clear_first": True},
                    depends_on=["step_2"],
                    preconditions=[{"check": "element_available", "name": "Editor de Texto"}],
                    expected_result="Texto inserido e visivel no campo de edicao.",
                    validation_criteria=[{"kind": "field_contains", "value": content[:40]}],
                ),
                PlanStep(
                    step_id="step_4",
                    title=f"Salvar arquivo em {pathlib.Path(save_path).name}",
                    action="save_file",
                    parameters={"file_path": save_path, "content": content},
                    depends_on=["step_3"],
                    preconditions=[{"check": "document_has_content"}],
                    expected_result=f"Arquivo salvo em disco em {save_path}.",
                    validation_criteria=[
                        {"kind": "file_exists", "path": save_path},
                        {"kind": "file_contains", "path": save_path, "value": content[:32]},
                    ],
                ),
            ]
            return TaskPlan(goal=goal, target_app="notepad.exe", steps=steps, planner_source="deterministic")

        # Scenario 4: Calculator interaction
        if any(kw in low for kw in ("calculadora", "calculator", "calc")):
            steps = [
                PlanStep(
                    step_id="step_1",
                    title="Abrir Calculadora",
                    action="open_app",
                    parameters={"app": "calc"},
                    expected_result="Janela da Calculadora aberta e responsiva.",
                    validation_criteria=[
                        {"kind": "window_title_contains", "value": "Calculadora"},
                        {"kind": "window_responsive"},
                    ],
                ),
                PlanStep(
                    step_id="step_2",
                    title="Pressionar botao Sete na Calculadora",
                    action="click",
                    parameters={"name": "Sete", "control_type": "Button"},
                    depends_on=["step_1"],
                    expected_result="Visor atualizado com o digito 7.",
                    validation_criteria=[{"kind": "state_changed"}],
                ),
            ]
            return TaskPlan(goal=goal, target_app="calc.exe", steps=steps, planner_source="deterministic")

        # Scenario 5: Generic adaptive interaction on any currently visible app
        if snapshot is not None and snapshot.elements:
            for el in snapshot.elements:
                if el.name and el.name.lower() in low and el.enabled:
                    if el.control_type == "Edit":
                        val = re.search(r"[\"']([^\"']+)[\"']", goal)
                        text_to_type = val.group(1) if val else goal
                        steps.append(
                            PlanStep(
                                step_id="step_1",
                                title=f"Preencher campo '{el.name}'",
                                action="type_text",
                                parameters={"name": el.name, "automation_id": el.automation_id, "text": text_to_type},
                                expected_result=f"Campo '{el.name}' preenchido.",
                                validation_criteria=[{"kind": "field_contains", "value": text_to_type[:32]}],
                            )
                        )
                    else:
                        steps.append(
                            PlanStep(
                                step_id="step_1",
                                title=f"Acionar controle '{el.name}'",
                                action="click",
                                parameters={"name": el.name, "automation_id": el.automation_id, "control_type": el.control_type},
                                expected_result=f"Controle '{el.name}' acionado com mudanca observavel.",
                                validation_criteria=[{"kind": "state_changed"}],
                            )
                        )
                    return TaskPlan(goal=goal, target_app=snapshot.app_name, steps=steps, planner_source="deterministic")

        # Default read-only inspection plan
        steps.append(
            PlanStep(
                step_id="step_1",
                title="Inspecionar ambiente grafico atual",
                action="observe",
                parameters={},
                expected_result="Snapshot atualizado do estado da interface.",
                validation_criteria=[{"kind": "window_responsive"}],
            )
        )
        return TaskPlan(goal=goal, target_app=snapshot.app_name if snapshot else "", steps=steps, planner_source="deterministic")

    def _apply_security_classification(self, plan: TaskPlan) -> None:
        risks: list[str] = []
        for step in plan.steps:
            needs_approval, op_class, reason = self.security_policy.requires_human_approval(
                step.action,
                {**step.parameters, "description": f"{step.title} {step.risk_reason}"},
            )
            step.operation_class = op_class
            step.requires_approval = needs_approval
            if needs_approval and not step.risk_reason:
                step.risk_reason = reason
            if needs_approval:
                risks.append(f"{step.step_id}: {reason}")
        plan.risks = risks
        plan.requires_human_approval = any(s.requires_approval for s in plan.steps)
