# -*- coding: utf-8 -*-
"""Cooperative cancellation tokens and execution budgets (loop prevention, retry/token/cost/time caps)."""
from __future__ import annotations

from dataclasses import dataclass, field
import threading
import time
from typing import Any, Callable

from win_gui_agent.errors import ErrorCode, WinGuiError


class TaskCancelledError(WinGuiError, RuntimeError):
    default_code = ErrorCode.TIMEOUT
    default_http_status = 499
    default_retryable = False


class BudgetExceededError(WinGuiError, RuntimeError):
    default_code = ErrorCode.POLICY_DENIED
    default_http_status = 429
    default_retryable = False


class CancellationToken:
    """Read-only view of a CancellationSource passed into engines and agents."""

    def __init__(self, source: "CancellationSource") -> None:
        self._source = source

    @property
    def is_cancelled(self) -> bool:
        return self._source.is_cancelled

    @property
    def reason(self) -> str:
        return self._source.reason

    def raise_if_cancelled(self) -> None:
        if self._source.is_cancelled:
            raise TaskCancelledError(
                f"Tarefa cancelada: {self._source.reason or 'solicitacao do usuario'}.",
                details={"reason": self._source.reason},
            )

    def wait(self, timeout_s: float) -> bool:
        """Sleep up to timeout_s, waking immediately if cancelled. Returns True if cancelled."""
        return self._source.wait(timeout_s)

    def on_cancel(self, callback: Callable[[str], None]) -> None:
        self._source.on_cancel(callback)


class CancellationSource:
    """Thread-safe controller for cancelling an in-flight automation task immediately."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._reason = ""
        self._callbacks: list[Callable[[str], None]] = []
        self.token = CancellationToken(self)

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def cancel(self, reason: str = "Cancelado pelo usuario") -> None:
        with self._lock:
            if self._event.is_set():
                return
            self._reason = str(reason or "Cancelado pelo usuario")
            self._event.set()
            cbs = list(self._callbacks)
        for cb in cbs:
            try:
                cb(self._reason)
            except Exception:  # noqa: BLE001
                pass

    def wait(self, timeout_s: float) -> bool:
        return self._event.wait(timeout=max(0.0, float(timeout_s)))

    def on_cancel(self, callback: Callable[[str], None]) -> None:
        already = False
        reason = ""
        with self._lock:
            if self._event.is_set():
                already = True
                reason = self._reason
            else:
                self._callbacks.append(callback)
        if already:
            try:
                callback(reason)
            except Exception:  # noqa: BLE001
                pass


@dataclass
class ExecutionBudget:
    """Hard operational boundaries preventing runaway tasks, infinite loops, and excessive model costs."""

    max_steps: int = 30
    max_total_retries: int = 8
    max_duration_s: float = 300.0
    max_tokens: int = 120_000
    max_cost_usd: float = 2.0
    max_identical_attempts: int = 2
    started_at: float = field(default_factory=time.monotonic)
    steps_executed: int = 0
    retries_used: int = 0
    tokens_used: int = 0
    cost_usd: float = 0.0
    _attempt_signatures: dict[str, int] = field(default_factory=dict)

    def check_time(self) -> None:
        elapsed = time.monotonic() - self.started_at
        if elapsed > self.max_duration_s:
            raise BudgetExceededError(
                f"Tempo maximo de execucao excedido ({elapsed:.1f}s > {self.max_duration_s:.1f}s).",
                details={"elapsed_s": round(elapsed, 2), "max_duration_s": self.max_duration_s},
            )

    def record_step(self) -> None:
        self.check_time()
        self.steps_executed += 1
        if self.steps_executed > self.max_steps:
            raise BudgetExceededError(
                f"Limite maximo de passos excedido ({self.steps_executed} > {self.max_steps}).",
                details={"steps_executed": self.steps_executed, "max_steps": self.max_steps},
            )

    def record_retry(self, signature: str = "") -> None:
        self.check_time()
        self.retries_used += 1
        if self.retries_used > self.max_total_retries:
            raise BudgetExceededError(
                f"Limite maximo de tentativas de recuperacao excedido ({self.retries_used} > {self.max_total_retries}).",
                details={"retries_used": self.retries_used, "max_total_retries": self.max_total_retries},
            )
        if signature:
            count = self._attempt_signatures.get(signature, 0) + 1
            self._attempt_signatures[signature] = count
            if count > self.max_identical_attempts:
                raise BudgetExceededError(
                    f"Loop detectado: mesma acao/estado repetido {count} vezes sem progresso.",
                    details={"signature": signature, "count": count},
                )

    def record_tokens(self, tokens: int, cost_usd: float = 0.0) -> None:
        self.tokens_used += max(0, int(tokens))
        self.cost_usd = round(self.cost_usd + max(0.0, float(cost_usd)), 6)
        if self.tokens_used > self.max_tokens:
            raise BudgetExceededError(
                f"Orcamento de tokens excedido ({self.tokens_used} > {self.max_tokens}).",
                details={"tokens_used": self.tokens_used, "max_tokens": self.max_tokens},
            )
        if self.cost_usd > self.max_cost_usd:
            raise BudgetExceededError(
                f"Orcamento maximo de custo excedido (${self.cost_usd:.4f} > ${self.max_cost_usd:.4f}).",
                details={"cost_usd": self.cost_usd, "max_cost_usd": self.max_cost_usd},
            )

    def would_loop(self, signature: str) -> bool:
        if not signature:
            return False
        return self._attempt_signatures.get(signature, 0) >= self.max_identical_attempts

    def snapshot(self) -> dict[str, Any]:
        return {
            "elapsed_s": round(time.monotonic() - self.started_at, 2),
            "max_duration_s": self.max_duration_s,
            "steps_executed": self.steps_executed,
            "max_steps": self.max_steps,
            "retries_used": self.retries_used,
            "max_total_retries": self.max_total_retries,
            "tokens_used": self.tokens_used,
            "max_tokens": self.max_tokens,
            "cost_usd": self.cost_usd,
            "max_cost_usd": self.max_cost_usd,
        }
