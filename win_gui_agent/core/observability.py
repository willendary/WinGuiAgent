# -*- coding: utf-8 -*-
"""Structured audit logging, correlated task tracing, token/cost tracking, and failure forensic diagnostics."""
from __future__ import annotations

from collections import deque
import datetime
import json
import pathlib
import threading
import time
from typing import Any

from win_gui_agent.core.contracts import TaskExecutionRecord, VerificationStatus
from win_gui_agent.logging_config import get_logger, scrub_secrets

_log = get_logger("core.observability")


class AuditLogger:
    """Append-only structured JSONL audit log with secret scrubbing and bounded in-memory query buffer."""

    def __init__(self, log_path: str | pathlib.Path | None = None, max_memory_entries: int = 1000) -> None:
        self._lock = threading.RLock()
        self._entries: deque[dict[str, Any]] = deque(maxlen=max(100, int(max_memory_entries)))
        self.log_path: pathlib.Path | None = pathlib.Path(log_path).resolve() if log_path else None
        if self.log_path is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._load_existing()

    def _load_existing(self) -> None:
        if self.log_path is None or not self.log_path.is_file():
            return
        try:
            with self.log_path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw_line in fh:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        parsed = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(parsed, dict):
                        self._entries.append(parsed)
        except OSError as exc:
            _log.warning("audit_log_reload_failed", extra={"data": {"error": str(exc)}})

    def record(
        self,
        category: str,
        action: str,
        *,
        correlation_id: str = "",
        task_id: str = "",
        actor: str = "system",
        status: str = "ok",
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        entry = {
            "ts": datetime.datetime.now(tz=datetime.timezone.utc).isoformat(timespec="milliseconds"),
            "epoch": round(time.time(), 3),
            "category": str(category),
            "action": str(action),
            "correlation_id": str(correlation_id),
            "task_id": str(task_id),
            "actor": str(actor),
            "status": str(status),
            "details": scrub_secrets(dict(details or {})),
        }
        with self._lock:
            self._entries.append(entry)
            if self.log_path is not None:
                try:
                    with self.log_path.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
                except OSError as exc:
                    _log.warning("audit_log_write_failed", extra={"data": {"error": str(exc)}})
        return entry

    def query(
        self,
        *,
        limit: int = 100,
        category: str = "",
        correlation_id: str = "",
        task_id: str = "",
    ) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._entries)
        if category:
            items = [e for e in items if e["category"] == category]
        if correlation_id:
            items = [e for e in items if e["correlation_id"] == correlation_id]
        if task_id:
            items = [e for e in items if e["task_id"] == task_id]
        return items[-max(1, int(limit)) :]


class TaskTracer:
    """In-memory and optional disk store of correlated TaskExecutionRecords with aggregate metrics."""

    def __init__(self, trace_dir: str | pathlib.Path | None = None, max_records: int = 200) -> None:
        self._lock = threading.RLock()
        self._records: dict[str, TaskExecutionRecord] = {}
        self._order: deque[str] = deque(maxlen=max(20, int(max_records)))
        self.trace_dir: pathlib.Path | None = pathlib.Path(trace_dir).resolve() if trace_dir else None
        if self.trace_dir is not None:
            self.trace_dir.mkdir(parents=True, exist_ok=True)

    def save(self, rec: TaskExecutionRecord) -> None:
        with self._lock:
            if rec.task_id not in self._records:
                if len(self._order) == self._order.maxlen:
                    oldest = self._order[0]
                    self._records.pop(oldest, None)
                self._order.append(rec.task_id)
            self._records[rec.task_id] = rec
            if self.trace_dir is not None:
                p = self.trace_dir / f"{rec.task_id}.json"
                safe_dict = scrub_secrets(rec.to_dict())
                try:
                    p.write_text(json.dumps(safe_dict, ensure_ascii=False, indent=2), encoding="utf-8")
                except OSError as exc:
                    _log.warning("task_trace_write_failed", extra={"data": {"task_id": rec.task_id, "error": str(exc)}})

    def get(self, task_id: str) -> TaskExecutionRecord | None:
        with self._lock:
            return self._records.get(task_id)

    def list_recent(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            ids = list(self._order)[-max(1, int(limit)) :]
            ids.reverse()
            return [scrub_secrets(self._records[tid].to_dict()) for tid in ids if tid in self._records]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            recs = list(self._records.values())
        total = len(recs)
        completed = sum(1 for r in recs if r.verification and r.verification.status == VerificationStatus.SUCCESS)
        partial = sum(1 for r in recs if r.verification and r.verification.status == VerificationStatus.PARTIAL)
        failed = sum(1 for r in recs if r.status.value == "FAILED" or (r.verification and r.verification.status == VerificationStatus.FAILED))
        cancelled = sum(1 for r in recs if r.status.value == "CANCELLED")
        running = sum(1 for r in recs if r.status.value in ("RUNNING", "PLANNING", "AWAITING_APPROVAL"))
        total_tokens = sum(r.token_usage.total_tokens for r in recs)
        total_cost = round(sum(r.token_usage.estimated_cost_usd for r in recs), 6)
        durations = [r.duration_s for r in recs if r.duration_s > 0]
        return {
            "total_tasks": total,
            "running": running,
            "completed": completed,
            "partial": partial,
            "failed": failed,
            "cancelled": cancelled,
            "success_rate": round((completed / total) * 100.0, 1) if total else 0.0,
            "avg_duration_s": round(sum(durations) / len(durations), 2) if durations else 0.0,
            "total_tokens": total_tokens,
            "total_cost_usd": total_cost,
        }


def diagnose_task_failure(rec: TaskExecutionRecord) -> dict[str, Any]:
    """Produce a structured forensic root-cause report explaining why an automation task failed or was partial."""
    failed_actions = [a for a in rec.actions if a.error or a.status.value in ("FAILED", "REJECTED", "CANCELLED")]
    failed_verifications = {
        sid: v.to_dict()
        for sid, v in rec.step_verifications.items()
        if v.status in (VerificationStatus.FAILED, VerificationStatus.UNKNOWN, VerificationStatus.PARTIAL)
    }

    root_cause = "Nenhum erro fatal registrado."
    category = "none"
    recommendations: list[str] = []

    if rec.status.value == "CANCELLED":
        category = "cancelled"
        root_cause = rec.error or "Tarefa cancelada antes da conclusao."
        recommendations.append("Reexecute a tarefa caso o cancelamento nao tenha sido intencional.")
    elif failed_actions:
        last_err = failed_actions[-1]
        root_cause = f"Falha na etapa '{last_err.step_id}' ({last_err.action_type}): {last_err.error or last_err.status}"
        ec = str(last_err.error_code or "")
        if "ELEMENT_NOT_FOUND" in ec:
            category = "element_resolution"
            recommendations.append("Habilite fusao OCR/Visao ou atualize os seletores de acessibilidade do elemento.")
        elif "UIPI" in ec or "POLICY_DENIED" in ec:
            category = "security_or_privilege"
            recommendations.append("Verifique o modo de seguranca, aprovacao humana ou elevacao UAC/UIPI.")
        elif "TIMEOUT" in ec:
            category = "timeout"
            recommendations.append("Aumente timeout_s ou verifique se a aplicacao alvo ficou sem responder.")
        else:
            category = "execution_error"
            recommendations.append("Inspecione as evidencias capturadas antes/depois e o estado da janela alvo.")
    elif failed_verifications:
        first_sid, first_v = next(iter(failed_verifications.items()))
        category = "verification_mismatch"
        root_cause = f"Verificacao da etapa '{first_sid}' retornou {first_v['status']}: {first_v['summary']}"
        recommendations.append("A API de acao concluiu, mas o resultado esperado nao foi confirmado por evidencias.")
    elif rec.error:
        category = "orchestration_error"
        root_cause = rec.error
        recommendations.append("Revise os logs estruturados usando correlation_id para detalhes do provedor ou plano.")

    return {
        "task_id": rec.task_id,
        "correlation_id": rec.correlation_id,
        "task_status": str(rec.status),
        "verification_status": str(rec.verification.status) if rec.verification else "NONE",
        "failure_category": category,
        "root_cause": root_cause,
        "failed_action_count": len(failed_actions),
        "recovery_attempts": len(rec.recoveries),
        "failed_verifications": failed_verifications,
        "recommendations": recommendations,
    }
