# -*- coding: utf-8 -*-
"""Typed domain contracts for autonomous planning, perception, execution, verification, recovery, and approval."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
import time
from typing import Any
import uuid


class OperationClass(StrEnum):
    """Six-tier operational risk classification enforced across agents, engines, plugins, and MCP."""

    READ = "read"
    REVERSIBLE_INTERACTION = "reversible_interaction"
    WRITE = "write"
    DESTRUCTIVE = "destructive"
    ADMINISTRATIVE = "administrative"
    EXTERNAL_COMMUNICATION = "external_communication"

    @property
    def risk_rank(self) -> int:
        return {
            OperationClass.READ: 1,
            OperationClass.REVERSIBLE_INTERACTION: 2,
            OperationClass.WRITE: 3,
            OperationClass.DESTRUCTIVE: 4,
            OperationClass.ADMINISTRATIVE: 5,
            OperationClass.EXTERNAL_COMMUNICATION: 6,
        }[self]

    @property
    def requires_human_approval_by_default(self) -> bool:
        return self in (
            OperationClass.DESTRUCTIVE,
            OperationClass.ADMINISTRATIVE,
            OperationClass.EXTERNAL_COMMUNICATION,
        )


class VerificationStatus(StrEnum):
    """Strict four-state verification outcome; SUCCESS always requires affirmative evidence."""

    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


class TaskStatus(StrEnum):
    PENDING = "PENDING"
    PLANNING = "PLANNING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class StepStatus(StrEnum):
    PENDING = "PENDING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    RUNNING = "RUNNING"
    VERIFIED = "VERIFIED"
    RECOVERED = "RECOVERED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    model: str = ""
    provider: str = ""

    def add(self, other: "TokenUsage") -> None:
        self.prompt_tokens += int(other.prompt_tokens)
        self.completion_tokens += int(other.completion_tokens)
        self.total_tokens += int(other.total_tokens or (other.prompt_tokens + other.completion_tokens))
        self.estimated_cost_usd = round(self.estimated_cost_usd + float(other.estimated_cost_usd), 6)
        if other.model and not self.model:
            self.model = other.model
        if other.provider and not self.provider:
            self.provider = other.provider

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class UIElement:
    """Normalized UI control fused from UIA, Win32, OCR, CV, or AI vision."""

    element_id: str
    ref: int | None = None
    name: str = ""
    text: str = ""
    control_type: str = ""
    cls: str = ""
    automation_id: str = ""
    source: str = "uia"  # uia | win32 | win32+uia | ocr | cv | ai_vision
    enabled: bool = True
    visible: bool = True
    is_password: bool = False
    value: str = ""
    rect: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    rel_rect: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    confidence: float = 1.0
    parent_id: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)

    @property
    def center_rel(self) -> list[int]:
        r = self.rel_rect if len(self.rel_rect) == 4 else self.rect
        if len(r) != 4:
            return [0, 0]
        return [(int(r[0]) + int(r[2])) // 2, (int(r[1]) + int(r[3])) // 2]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["center_rel"] = self.center_rel
        return d

    def to_compact_dict(self) -> dict[str, Any]:
        return {
            "id": self.element_id,
            "ref": self.ref,
            "type": self.control_type or self.cls,
            "name": "***" if self.is_password else self.name,
            "text": "***" if self.is_password else self.text,
            "aid": self.automation_id,
            "enabled": self.enabled,
            "rect": self.rel_rect,
            "source": self.source,
            "confidence": round(self.confidence, 3),
        }


@dataclass
class UIStateSnapshot:
    """Multi-source perceived snapshot of the active Windows desktop/application state."""

    snapshot_id: str = field(default_factory=lambda: f"snap_{uuid.uuid4().hex[:10]}")
    ts: float = field(default_factory=time.time)
    session_id: str = "default"
    app_name: str = ""
    process_name: str = ""
    pid: int | None = None
    window_hwnd: int = 0
    window_title: str = ""
    window_cls: str = ""
    window_rect: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    is_focused: bool = True
    is_responding: bool = True
    elements: list[UIElement] = field(default_factory=list)
    windows: list[dict[str, Any]] = field(default_factory=list)
    ocr_text: str = ""
    ocr_lines: list[dict[str, Any]] = field(default_factory=list)
    dialogs: list[dict[str, Any]] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)
    screenshot_path: str | None = None
    state_hash: str = ""
    sources_used: list[str] = field(default_factory=list)
    visual_changed: bool | None = None
    visual_diff_ratio: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "ts": self.ts,
            "session_id": self.session_id,
            "app_name": self.app_name,
            "process_name": self.process_name,
            "pid": self.pid,
            "window_hwnd": self.window_hwnd,
            "window_title": self.window_title,
            "window_cls": self.window_cls,
            "window_rect": list(self.window_rect),
            "is_focused": self.is_focused,
            "is_responding": self.is_responding,
            "elements": [e.to_dict() for e in self.elements],
            "windows": list(self.windows),
            "ocr_text": self.ocr_text,
            "ocr_lines": list(self.ocr_lines),
            "dialogs": list(self.dialogs),
            "tables": list(self.tables),
            "screenshot_path": self.screenshot_path,
            "state_hash": self.state_hash,
            "sources_used": list(self.sources_used),
            "visual_changed": self.visual_changed,
            "visual_diff_ratio": self.visual_diff_ratio,
            "metadata": dict(self.metadata),
        }


@dataclass
class Evidence:
    """Concrete verification or execution evidence item."""

    kind: str  # window_state | element_value | file_exists | visual_diff | ocr_match | process_state | command_output | api_response
    summary: str
    passed: bool | None = None
    data: dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PlanStep:
    """Structured, validatable unit of work inside a TaskPlan."""

    step_id: str
    title: str
    action: str  # launch | activate_window | inspect | click | double_click | type | key | shortcut | hover | scroll | select | checkbox | menu | file_dialog | wait_for | screenshot | read_table | verify_file | noop
    parameters: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    preconditions: list[dict[str, Any]] = field(default_factory=list)
    expected_result: str = ""
    validation_criteria: list[dict[str, Any]] = field(default_factory=list)
    operation_class: OperationClass = OperationClass.REVERSIBLE_INTERACTION
    risk_reason: str = ""
    requires_approval: bool = False
    timeout_s: float = 20.0
    max_retries: int = 2
    recoverable: bool = True
    status: StepStatus = StepStatus.PENDING

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["operation_class"] = str(self.operation_class)
        d["status"] = str(self.status)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PlanStep":
        op_raw = str(data.get("operation_class") or OperationClass.REVERSIBLE_INTERACTION).lower()
        try:
            op = OperationClass(op_raw)
        except ValueError:
            op = OperationClass.REVERSIBLE_INTERACTION
        st_raw = str(data.get("status") or StepStatus.PENDING).upper()
        try:
            st = StepStatus(st_raw)
        except ValueError:
            st = StepStatus.PENDING
        return cls(
            step_id=str(data.get("step_id") or f"step_{uuid.uuid4().hex[:6]}"),
            title=str(data.get("title") or data.get("action") or "Untitled step"),
            action=str(data.get("action") or "noop").strip().lower(),
            parameters=dict(data.get("parameters") or {}),
            depends_on=[str(x) for x in (data.get("depends_on") or [])],
            preconditions=[dict(x) for x in (data.get("preconditions") or []) if isinstance(x, dict)],
            expected_result=str(data.get("expected_result") or ""),
            validation_criteria=[dict(x) for x in (data.get("validation_criteria") or []) if isinstance(x, dict)],
            operation_class=op,
            risk_reason=str(data.get("risk_reason") or ""),
            requires_approval=bool(data.get("requires_approval", op.requires_human_approval_by_default)),
            timeout_s=max(1.0, float(data.get("timeout_s", 20.0))),
            max_retries=max(0, min(5, int(data.get("max_retries", 2)))),
            recoverable=bool(data.get("recoverable", True)),
            status=st,
        )


@dataclass
class TaskPlan:
    """Validated structured execution plan generated from a natural-language request."""

    plan_id: str = field(default_factory=lambda: f"plan_{uuid.uuid4().hex[:10]}")
    goal: str = ""
    target_app: str = ""
    steps: list[PlanStep] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    requires_human_approval: bool = False
    planner_source: str = "deterministic"  # ai | deterministic | hybrid
    created_at: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> list[str]:
        """Validate structural integrity, step IDs, and acyclic dependency graph."""
        errors: list[str] = []
        if not self.goal.strip():
            errors.append("Plan goal must not be empty.")
        if not self.steps:
            errors.append("Plan must contain at least one step.")
        seen_ids: set[str] = set()
        for step in self.steps:
            if not step.step_id.strip():
                errors.append("Every step must have a non-empty step_id.")
            if step.step_id in seen_ids:
                errors.append(f"Duplicate step_id: {step.step_id!r}.")
            seen_ids.add(step.step_id)
            if not step.action.strip():
                errors.append(f"Step {step.step_id!r} missing action.")

        # Validate dependencies & detect cycles (DFS)
        deps_map = {s.step_id: list(s.depends_on) for s in self.steps}
        for sid, deps in deps_map.items():
            for d in deps:
                if d not in deps_map:
                    errors.append(f"Step {sid!r} depends on unknown step {d!r}.")
                if d == sid:
                    errors.append(f"Step {sid!r} cannot depend on itself.")

        visiting: set[str] = set()
        visited: set[str] = set()

        def _has_cycle(node: str) -> bool:
            if node in visiting:
                return True
            if node in visited:
                return False
            visiting.add(node)
            for nxt in deps_map.get(node, []):
                if nxt in deps_map and _has_cycle(nxt):
                    return True
            visiting.remove(node)
            visited.add(node)
            return False

        for sid in deps_map:
            if _has_cycle(sid):
                errors.append(f"Dependency cycle detected involving step {sid!r}.")
                break

        self.requires_human_approval = any(s.requires_approval for s in self.steps)
        return errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "goal": self.goal,
            "target_app": self.target_app,
            "steps": [s.to_dict() for s in self.steps],
            "assumptions": list(self.assumptions),
            "risks": list(self.risks),
            "requires_human_approval": any(s.requires_approval for s in self.steps) or self.requires_human_approval,
            "planner_source": self.planner_source,
            "created_at": self.created_at,
            "metadata": dict(self.metadata),
        }


@dataclass
class ActionRecord:
    """Complete execution trace of a single attempted action."""

    action_id: str = field(default_factory=lambda: f"act_{uuid.uuid4().hex[:10]}")
    step_id: str = ""
    action_type: str = ""
    parameters: dict[str, Any] = field(default_factory=dict)
    preconditions_met: bool = True
    timeout_s: float = 20.0
    started_at: float = field(default_factory=time.time)
    ended_at: float | None = None
    duration_ms: float = 0.0
    api_succeeded: bool = False
    status: StepStatus = StepStatus.PENDING
    result: dict[str, Any] = field(default_factory=dict)
    evidences: list[Evidence] = field(default_factory=list)
    error: str | None = None
    error_code: str | None = None
    recoverable: bool = True
    attempt: int = 1
    resolution_strategy: str = ""
    resolution_confidence: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["status"] = str(self.status)
        d["evidences"] = [e.to_dict() for e in self.evidences]
        return d


@dataclass
class VerificationResult:
    """Independent post-action or post-goal verification verdict."""

    status: VerificationStatus
    summary: str
    evidences: list[Evidence] = field(default_factory=list)
    confidence: float = 0.0
    missing_criteria: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Hard safety invariant: NEVER claim SUCCESS without at least one affirmative evidence record.
        if self.status == VerificationStatus.SUCCESS:
            affirmative = [e for e in self.evidences if e.passed is True]
            if not affirmative:
                self.status = VerificationStatus.UNKNOWN
                self.confidence = min(self.confidence, 0.25)
                self.summary = f"Downgraded to UNKNOWN (no affirmative evidence): {self.summary}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": str(self.status),
            "summary": self.summary,
            "evidences": [e.to_dict() for e in self.evidences],
            "confidence": round(self.confidence, 3),
            "missing_criteria": list(self.missing_criteria),
            "details": dict(self.details),
        }


@dataclass
class RecoveryDecision:
    """Controlled recovery plan produced after analyzing a step failure."""

    should_retry: bool
    strategy: str  # refocus | relocate_adaptive | wait_and_retry | dismiss_dialog | escalate_approval | abort
    reason: str
    adjusted_parameters: dict[str, Any] = field(default_factory=dict)
    wait_before_retry_s: float = 0.0
    requires_approval: bool = False
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ApprovalRequest:
    """Explicit human authorization request for sensitive or high-risk operations."""

    approval_id: str = field(default_factory=lambda: f"apr_{uuid.uuid4().hex[:10]}")
    task_id: str = ""
    step_id: str = ""
    action: str = ""
    operation_class: OperationClass = OperationClass.DESTRUCTIVE
    reason: str = ""
    parameters_preview: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + 300.0)
    status: str = "PENDING"  # PENDING | APPROVED | REJECTED | EXPIRED

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["operation_class"] = str(self.operation_class)
        return d


@dataclass
class ApprovalDecision:
    """Cryptographically verifiable human approval token."""

    approval_id: str
    approved: bool
    decided_by: str
    decided_at: float = field(default_factory=time.time)
    note: str = ""
    token: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TaskExecutionRecord:
    """End-to-end correlated record of an autonomous automation task."""

    task_id: str = field(default_factory=lambda: f"task_{uuid.uuid4().hex[:10]}")
    correlation_id: str = field(default_factory=lambda: f"corr_{uuid.uuid4().hex[:12]}")
    session_id: str = "default"
    request: str = ""
    status: TaskStatus = TaskStatus.PENDING
    verification: VerificationResult | None = None
    plan: TaskPlan | None = None
    actions: list[ActionRecord] = field(default_factory=list)
    step_verifications: dict[str, VerificationResult] = field(default_factory=dict)
    recoveries: list[dict[str, Any]] = field(default_factory=list)
    approvals: list[ApprovalRequest] = field(default_factory=list)
    agents_involved: list[str] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    token_usage: TokenUsage = field(default_factory=TokenUsage)
    started_at: float = field(default_factory=time.time)
    ended_at: float | None = None
    duration_s: float = 0.0
    error: str | None = None
    summary: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "correlation_id": self.correlation_id,
            "session_id": self.session_id,
            "request": self.request,
            "status": str(self.status),
            "verification": self.verification.to_dict() if self.verification else None,
            "plan": self.plan.to_dict() if self.plan else None,
            "actions": [a.to_dict() for a in self.actions],
            "step_verifications": {k: v.to_dict() for k, v in self.step_verifications.items()},
            "recoveries": list(self.recoveries),
            "approvals": [a.to_dict() for a in self.approvals],
            "agents_involved": list(self.agents_involved),
            "tools_used": list(self.tools_used),
            "token_usage": self.token_usage.to_dict(),
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "duration_s": round(self.duration_s, 3),
            "error": self.error,
            "summary": self.summary,
            "metadata": dict(self.metadata),
        }
