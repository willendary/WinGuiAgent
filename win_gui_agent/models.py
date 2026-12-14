# -*- coding: utf-8 -*-
"""Typed data contracts for WinGuiAgent responses, elements, windows, audits, and errors."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any, TypedDict

SCHEMA_VERSION = "1.1"


class ErrorPayload(TypedDict, total=False):
    error: str
    error_type: str
    error_code: str
    http_status: int
    retryable: bool
    hint: str
    details: dict[str, Any]


class WindowInfo(TypedDict, total=False):
    hwnd: int
    pid: int
    cls: str
    title: str
    rect: list[int]
    visual_rect: list[int]
    width: int
    height: int
    minimized: bool


class ElementInfo(TypedDict, total=False):
    ref: int
    source: str
    hwnd: int
    cls: str
    control_type: str
    name: str
    text: str
    automation_id: str
    value: str
    enabled: bool
    is_password: bool
    rect: list[int]
    rel_rect: list[int]
    center_screen: list[int]
    center_rel: list[int]
    name_source: str


class UipiInfo(TypedDict, total=False):
    self_elevated: bool
    target_elevated: bool | None
    uipi_blocked: bool
    warning: str | None


class PerfSample(TypedDict, total=False):
    ts: float
    action: str
    process_count: int
    working_set_mb: float
    peak_working_set_mb: float
    private_mb: float
    gdi_handles: int
    user_handles: int
    kernel_handles: int
    cpu_time_s: float
    latency_ms: float | None


class ActionResult(TypedDict, total=False):
    action: str
    window: WindowInfo
    detail: dict[str, Any]
    state: dict[str, Any]


class DiffResult(TypedDict, total=False):
    passed: bool
    diff_ratio: float
    ssim: float | None
    changed_pixels: int
    total_pixels: int
    changed_regions: list[list[int]]
    auto_masked_rects: list[list[int]]
    diff_png: str | None


class AuditIssue(TypedDict, total=False):
    id: str
    rule: str
    severity: str
    criterion: str
    message: str
    recommendation: str
    rect: list[int]
    refs: list[int]


class AuditResult(TypedDict, total=False):
    passed: bool
    window_cls: str
    error_count: int
    warning_count: int
    info_count: int
    issues: list[AuditIssue]
    lint_png: str | None


class HealthStatus(TypedDict, total=False):
    ok: bool
    active_pid: int | None
    tracked_pids: list[int]
    mode: str
    input_mode: str
    sandbox: str
    desktop: str
    uipi: UipiInfo
    perf_latest: PerfSample | None
    video_active: bool
    recorded_steps: int
    out_dir: str
    tmp_dir: str | None


def to_contract_dict(obj: Any) -> Any:
    """Recursively convert dataclasses into plain JSON-serializable dicts."""
    if is_dataclass(obj) and not isinstance(obj, type):
        return asdict(obj)
    if isinstance(obj, list):
        return [to_contract_dict(x) for x in obj]
    if isinstance(obj, dict):
        return {k: to_contract_dict(v) for k, v in obj.items()}
    return obj
