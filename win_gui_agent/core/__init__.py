# -*- coding: utf-8 -*-
"""Core platform engine, typed contracts, event bus, cancellation, budget, and observability."""
from __future__ import annotations

from win_gui_agent.core.cancellation import (
    BudgetExceededError,
    CancellationSource,
    CancellationToken,
    ExecutionBudget,
    TaskCancelledError,
)
from win_gui_agent.core.contracts import (
    ActionRecord,
    ApprovalDecision,
    ApprovalRequest,
    Evidence,
    OperationClass,
    PlanStep,
    RecoveryDecision,
    StepStatus,
    TaskExecutionRecord,
    TaskPlan,
    TaskStatus,
    TokenUsage,
    UIElement,
    UIStateSnapshot,
    VerificationResult,
    VerificationStatus,
)
from win_gui_agent.core.engine import CoreEngine, ResourceSnapshot, sample_agent_resources
from win_gui_agent.core.events import Event, EventBus
from win_gui_agent.core.observability import AuditLogger, TaskTracer, diagnose_task_failure

__all__ = [
    "ActionRecord",
    "ApprovalDecision",
    "ApprovalRequest",
    "AuditLogger",
    "BudgetExceededError",
    "CancellationSource",
    "CancellationToken",
    "CoreEngine",
    "Event",
    "EventBus",
    "Evidence",
    "ExecutionBudget",
    "OperationClass",
    "PlanStep",
    "RecoveryDecision",
    "ResourceSnapshot",
    "StepStatus",
    "TaskCancelledError",
    "TaskExecutionRecord",
    "TaskPlan",
    "TaskStatus",
    "TaskTracer",
    "TokenUsage",
    "UIElement",
    "UIStateSnapshot",
    "VerificationResult",
    "VerificationStatus",
    "diagnose_task_failure",
    "sample_agent_resources",
]
