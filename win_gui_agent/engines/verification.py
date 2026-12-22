# -*- coding: utf-8 -*-
"""Verification Engine: strictly evidence-backed post-action verification (SUCCESS / PARTIAL / FAILED / UNKNOWN)."""
from __future__ import annotations

import pathlib
from typing import Any

from win_gui_agent.core.contracts import (
    ActionRecord,
    Evidence,
    PlanStep,
    StepStatus,
    UIStateSnapshot,
    VerificationResult,
    VerificationStatus,
)
from win_gui_agent.engines.perception import PerceptionEngine


class VerificationEngine:
    """Validates whether each step achieved its expected outcome using concrete observable evidence.

    Hard architectural invariant:
    - Never marks SUCCESS just because an API call returned `ok=True`.
    - Every SUCCESS requires at least one affirmative Evidence(passed=True).
    """

    def __init__(self, perception: PerceptionEngine) -> None:
        self.perception = perception

    def verify_step(
        self,
        step: PlanStep,
        action_record: ActionRecord,
        before: UIStateSnapshot | None,
        after: UIStateSnapshot | None,
    ) -> VerificationResult:
        if action_record.status == StepStatus.CANCELLED:
            return VerificationResult(
                status=VerificationStatus.FAILED,
                confidence=1.0,
                summary="Etapa cancelada antes da conclusao.",
                missing_criteria=["step_cancelled"],
                evidences=[Evidence(kind="process_state", summary=action_record.error or "Cancelada", passed=False)],
            )

        if action_record.status == StepStatus.FAILED:
            return VerificationResult(
                status=VerificationStatus.FAILED,
                confidence=1.0,
                summary=f"Acao falhou durante execucao: {action_record.error}",
                missing_criteria=["action_execution_error"],
                evidences=[Evidence(kind="api_response", summary=action_record.error or "Erro", passed=False)],
            )

        evidences: list[Evidence] = []
        passed: list[str] = []
        failed: list[str] = []

        # 1. Crash / hang check
        if after is not None:
            if after.metadata.get("crashed"):
                failed.append("process_not_crashed")
                evidences.append(Evidence(kind="process_state", summary="Aplicacao encerrou com crash apos a acao.", passed=False))
            elif not after.is_responding:
                failed.append("window_responsive")
                evidences.append(Evidence(kind="window_state", summary=f"Janela '{after.window_title}' esta travada/nao responsiva.", passed=False))

        # 2. Objective UI state diff
        diff = self.perception.detect_changes(before, after) if (before is not None and after is not None) else None
        if diff is not None:
            evidences.append(Evidence(kind="visual_diff", summary=diff.summary, passed=None, data=diff.to_dict()))

        criteria = list(step.validation_criteria or [])
        if not criteria:
            criteria = self._default_criteria_for_action(step, action_record)

        for crit in criteria:
            label = str(crit.get("kind") or "custom")
            ok, ev = self._evaluate_criterion(crit, step, action_record, before, after, diff)
            if ok is True:
                passed.append(label)
                if ev:
                    evidences.append(ev)
            elif ok is False:
                failed.append(label)
                if ev:
                    evidences.append(ev)
            elif ev:
                evidences.append(ev)

        if failed and not passed:
            return VerificationResult(
                status=VerificationStatus.FAILED,
                confidence=0.95,
                summary=f"Validacao falhou em {len(failed)} criterio(s): {', '.join(failed)}.",
                evidences=evidences,
                missing_criteria=failed,
            )

        if failed and passed:
            return VerificationResult(
                status=VerificationStatus.PARTIAL,
                confidence=round(len(passed) / max(1, len(passed) + len(failed)), 2),
                summary=f"Resultado parcial: {len(passed)} criterio(s) atendido(s), {len(failed)} falharam ({', '.join(failed)}).",
                evidences=evidences,
                missing_criteria=failed,
            )

        if passed and any(e.passed is True for e in evidences):
            return VerificationResult(
                status=VerificationStatus.SUCCESS,
                confidence=0.95 if len(passed) == len(criteria) else 0.82,
                summary=f"Validacao comprovada por evidencia ({len(passed)} criterio(s) verificado(s)).",
                evidences=evidences,
                missing_criteria=[],
            )

        return VerificationResult(
            status=VerificationStatus.UNKNOWN,
            confidence=0.0,
            summary="Nenhuma evidencia objetiva disponivel para comprovar o resultado da etapa.",
            evidences=evidences,
            missing_criteria=[str(c.get("kind") or "unknown") for c in criteria],
        )

    @staticmethod
    def _default_criteria_for_action(step: PlanStep, record: ActionRecord) -> list[dict[str, Any]]:
        act = step.action.lower()
        if act in ("save_file", "write_file", "save"):
            fpath = str(record.result.get("file_path") or step.parameters.get("file_path") or step.parameters.get("path") or "")
            return [{"kind": "file_exists", "path": fpath}] if fpath else [{"kind": "state_changed"}]
        if act in ("delete_file", "remove_file"):
            fpath = str(record.result.get("file_path") or step.parameters.get("file_path") or step.parameters.get("path") or "")
            return [{"kind": "file_not_exists", "path": fpath}] if fpath else [{"kind": "state_changed"}]
        if act in ("type", "type_text", "set_value"):
            txt = str(step.parameters.get("text") or step.parameters.get("value") or "")
            return [{"kind": "field_contains", "value": txt[:32]}] if txt else [{"kind": "state_changed"}]
        if act in ("open_app", "start", "launch", "observe", "perceive", "inspect", "wait", "wait_for", "focus"):
            return [{"kind": "window_responsive"}]
        return [{"kind": "state_changed"}]

    @staticmethod
    def _resolve_file_path(raw_target: str, record: ActionRecord) -> pathlib.Path:
        actual = str(record.result.get("file_path") or "").strip()
        if actual:
            p_actual = pathlib.Path(actual)
            if p_actual.exists() or pathlib.Path(raw_target).name == p_actual.name:
                return p_actual
        return pathlib.Path(raw_target)

    def _evaluate_criterion(
        self,
        criterion: dict[str, Any],
        step: PlanStep,
        record: ActionRecord,
        before: UIStateSnapshot | None,
        after: UIStateSnapshot | None,
        diff: Any,
    ) -> tuple[bool | None, Evidence | None]:
        kind = str(criterion.get("kind") or "").strip().lower()

        if kind == "window_responsive":
            if after is None:
                return None, Evidence(kind="window_state", summary="Sem snapshot posterior para verificar responsividade.", passed=None)
            ok = bool(after.is_responding and not after.metadata.get("crashed"))
            return ok, Evidence(
                kind="window_state",
                summary=f"Janela '{after.window_title}' responsiva={ok}.",
                passed=ok,
                data={"window_title": after.window_title, "responsive": ok},
            )

        if kind == "window_title_contains":
            needle = str(criterion.get("value") or "").strip().lower()
            if after is None:
                return False, Evidence(kind="window_state", summary="Sem janela observada apos a acao.", passed=False)
            ok = needle in after.window_title.lower()
            return ok, Evidence(
                kind="window_state",
                summary=f"Titulo '{after.window_title}' contem '{needle}': {ok}.",
                passed=ok,
                data={"actual": after.window_title, "expected_substring": needle},
            )

        if kind == "field_contains":
            needle = str(criterion.get("value") or "").strip()
            if after is None:
                return False, Evidence(kind="element_value", summary="Sem snapshot posterior para verificar campo.", passed=False)
            matched_el = None
            for el in after.elements:
                if needle.lower() in (el.value or "").lower():
                    matched_el = el
                    break
            ok = matched_el is not None
            return ok, Evidence(
                kind="element_value",
                summary=(
                    f"Campo '{matched_el.name}' contem o texto esperado."
                    if matched_el
                    else f"Nenhum campo contem o texto esperado ('{needle[:32]}')."
                ),
                passed=ok,
                data={"matched_element": matched_el.name if matched_el else None},
            )

        if kind == "file_exists":
            target = str(criterion.get("path") or step.parameters.get("file_path") or "")
            p = self._resolve_file_path(target, record)
            ok = p.is_file()
            size = p.stat().st_size if ok else 0
            return ok, Evidence(
                kind="file_exists",
                summary=f"Arquivo '{p}' existe em disco: {ok} ({size} bytes).",
                passed=ok,
                data={"path": str(p), "exists": ok, "size_bytes": size},
            )

        if kind == "file_not_exists":
            target = str(criterion.get("path") or step.parameters.get("file_path") or "")
            p = self._resolve_file_path(target, record)
            ok = not p.exists()
            return ok, Evidence(
                kind="file_exists",
                summary=f"Arquivo '{p}' removido do disco: {ok}.",
                passed=ok,
                data={"path": str(p), "removed": ok},
            )

        if kind == "file_contains":
            needle = str(criterion.get("value") or "").strip()
            target = str(criterion.get("path") or record.result.get("file_path") or step.parameters.get("file_path") or "")
            if not target:
                return None, Evidence(kind="file_exists", summary="Caminho ausente para validar conteudo.", passed=None)
            p = self._resolve_file_path(target, record)
            if not p.is_file():
                return False, Evidence(kind="file_exists", summary=f"Arquivo '{p}' nao encontrado para validar conteudo.", passed=False)
            content = p.read_text(encoding="utf-8", errors="replace")
            ok = needle.lower() in content.lower()
            return ok, Evidence(
                kind="file_exists",
                summary=f"Conteudo esperado encontrado em '{p.name}': {ok}.",
                passed=ok,
                data={"path": str(p), "matched": ok},
            )

        if kind == "state_changed":
            if diff is None:
                return None, Evidence(kind="visual_diff", summary="Nao foi possivel comparar estado antes/depois.", passed=None)
            ok = bool(diff.changed)
            return ok, Evidence(
                kind="visual_diff",
                summary=f"Mudanca de estado observada={ok}: {diff.summary}",
                passed=ok,
            )

        if kind == "dialog_closed":
            if after is None:
                return None, Evidence(kind="window_state", summary="Sem snapshot posterior.", passed=None)
            ok = not bool(after.dialogs)
            return ok, Evidence(kind="window_state", summary=f"Dialogo fechado={ok}.", passed=ok)

        if kind == "dialog_open":
            expected_dlg = str(criterion.get("value") or "").strip().lower()
            if after is None:
                return False, Evidence(kind="window_state", summary="Sem snapshot posterior.", passed=False)
            cur = str(after.dialogs[0].get("title") or "") if after.dialogs else ""
            ok = bool(cur and expected_dlg in cur.lower())
            return ok, Evidence(kind="window_state", summary=f"Dialogo '{cur}' corresponde a '{expected_dlg}': {ok}.", passed=ok)

        if kind == "command_completed":
            if "exit_code" in record.result:
                ok = int(record.result["exit_code"]) == 0
                return ok, Evidence(kind="command_output", summary=f"Exit code={record.result['exit_code']}", passed=ok)
            return None, Evidence(kind="command_output", summary="Sem codigo de saida observavel.", passed=None)

        return None, Evidence(kind="ocr_match", summary=f"Criterio '{kind}' sem evidencia objetiva.", passed=None)
