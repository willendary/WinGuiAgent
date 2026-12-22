# -*- coding: utf-8 -*-
"""CoreEngine: lifecycle, component registry, resource monitoring, event bus, and centralized error handling."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import os
import pathlib
import sys
import threading
import time
from typing import Any

from win_gui_agent.config import WinGuiSettings
from win_gui_agent.core.events import EventBus
from win_gui_agent.core.observability import AuditLogger, TaskTracer
from win_gui_agent.logging_config import get_logger

_log = get_logger("core.engine")


@dataclass
class ResourceSnapshot:
    ts: float
    pid: int
    cpu_percent: float
    memory_rss_mb: float
    threads: int
    open_fds_or_handles: int
    platform: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_LAST_CPU_SAMPLE: tuple[float, float] | None = None
_CPU_LOCK = threading.Lock()


def sample_agent_resources() -> ResourceSnapshot:
    """Collect real cross-platform CPU, RAM (RSS MB), thread count, and handle/FD count for the WinGuiAgent process."""
    global _LAST_CPU_SAMPLE
    now_wall = time.monotonic()
    now_cpu = time.process_time()
    cpu_pct = 0.0
    with _CPU_LOCK:
        if _LAST_CPU_SAMPLE is not None:
            prev_wall, prev_cpu = _LAST_CPU_SAMPLE
            dw = now_wall - prev_wall
            if dw > 0.01:
                cpu_pct = round(max(0.0, min(100.0 * (os.cpu_count() or 1), ((now_cpu - prev_cpu) / dw) * 100.0)), 2)
        _LAST_CPU_SAMPLE = (now_wall, now_cpu)

    rss_mb = 0.0
    handles = 0
    pid = os.getpid()

    if sys.platform == "win32":
        try:
            from win_gui_agent.diagnostics import sample_process_metrics

            m = sample_process_metrics([pid])
            rss_mb = float(m.get("working_set_mb", 0.0))
            handles = int(m.get("kernel_handles", 0))
        except Exception:  # noqa: BLE001
            pass
    else:
        # Real Linux /proc/self metrics (zero external deps)
        try:
            status_txt = pathlib.Path("/proc/self/status").read_text(encoding="utf-8", errors="replace")
            for line in status_txt.splitlines():
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    rss_mb = round(kb / 1024.0, 2)
                    break
        except OSError:
            pass
        try:
            handles = len(os.listdir("/proc/self/fd"))
        except OSError:
            handles = 0

    return ResourceSnapshot(
        ts=round(time.time(), 3),
        pid=pid,
        cpu_percent=cpu_pct,
        memory_rss_mb=rss_mb,
        threads=threading.active_count(),
        open_fds_or_handles=handles,
        platform=sys.platform,
    )


class CoreEngine:
    """Provider-agnostic platform kernel coordinating components, events, audit logs, and graceful shutdown."""

    def __init__(
        self,
        *,
        settings: WinGuiSettings | None = None,
        data_dir: str | pathlib.Path | None = None,
    ) -> None:
        self.settings = settings or WinGuiSettings.load()
        base = pathlib.Path(data_dir).resolve() if data_dir else (pathlib.Path(self.settings.temp_root) / "core").resolve()
        self.data_dir = base
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.event_bus = EventBus()
        self.audit_logger = AuditLogger(log_path=self.data_dir / "audit.jsonl")
        self.task_tracer = TaskTracer(trace_dir=self.data_dir / "traces")
        self._lock = threading.RLock()
        self._components: dict[str, Any] = {}
        self._started = False
        self._started_at: float | None = None

    def register_component(self, name: str, component: Any) -> None:
        key = name.strip()
        if not key:
            raise ValueError("Component name must not be empty.")
        with self._lock:
            self._components[key] = component
        self.event_bus.publish("core.component_registered", {"name": key}, source="core")

    def get_component(self, name: str) -> Any | None:
        with self._lock:
            return self._components.get(name.strip())

    def list_components(self) -> list[str]:
        with self._lock:
            return sorted(self._components.keys())

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._started:
                return self.status()
            self._started = True
            self._started_at = time.time()
            comps = list(self._components.items())
        for name, comp in comps:
            start_fn = getattr(comp, "start", None)
            if callable(start_fn):
                try:
                    start_fn()
                except Exception as exc:  # noqa: BLE001
                    _log.warning("component_start_failed", extra={"data": {"component": name, "error": str(exc)}})
        self.audit_logger.record("core", "engine_started", details={"components": self.list_components()})
        self.event_bus.publish("core.started", {"components": self.list_components()}, source="core")
        return self.status()

    def shutdown(self) -> dict[str, Any]:
        with self._lock:
            if not self._started and not self._components:
                return {"stopped": True}
            self._started = False
            comps = list(reversed(list(self._components.items())))
        errors: list[dict[str, str]] = []
        for name, comp in comps:
            for method_name in ("shutdown", "close", "stop"):
                fn = getattr(comp, method_name, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception as exc:  # noqa: BLE001
                        errors.append({"component": name, "error": str(exc)})
                    break
        self.audit_logger.record("core", "engine_stopped", details={"errors": errors})
        self.event_bus.publish("core.stopped", {"errors": errors}, source="core")
        return {"stopped": True, "errors": errors}

    def status(self) -> dict[str, Any]:
        res = sample_agent_resources()
        uptime_s = round(time.time() - self._started_at, 2) if self._started_at else 0.0
        return {
            "started": self._started,
            "uptime_s": uptime_s,
            "components": self.list_components(),
            "resources": res.to_dict(),
            "task_stats": self.task_tracer.stats(),
            "data_dir": str(self.data_dir),
        }
