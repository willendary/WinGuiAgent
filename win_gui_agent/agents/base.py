# -*- coding: utf-8 -*-
"""Base class for all specialized agents in WinGuiAgent v2.0."""
from __future__ import annotations

from typing import Any

from win_gui_agent.core.events import EventBus
from win_gui_agent.core.observability import AuditLogger


class BaseAgent:
    """Common foundation for specialized agents with structured events and audit logging."""

    agent_name: str = "base_agent"
    role: str = "generic"

    def __init__(
        self,
        *,
        event_bus: EventBus | None = None,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        self.event_bus = event_bus or EventBus()
        self.audit_logger = audit_logger or AuditLogger()

    def emit(self, topic: str, payload: dict[str, Any] | None = None, *, correlation_id: str = "") -> None:
        self.event_bus.publish(
            topic,
            payload or {},
            source=self.agent_name,
            correlation_id=correlation_id,
        )

    def audit(
        self,
        action: str,
        details: dict[str, Any] | None = None,
        *,
        task_id: str = "",
        correlation_id: str = "",
        status: str = "ok",
    ) -> None:
        self.audit_logger.record(
            self.role,
            action,
            correlation_id=correlation_id,
            task_id=task_id,
            actor=self.agent_name,
            status=status,
            details=details or {},
        )
