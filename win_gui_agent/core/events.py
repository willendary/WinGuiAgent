# -*- coding: utf-8 -*-
"""Thread-safe internal EventBus for loose coupling between Core, Engines, Agents, and Studio UI."""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
import threading
import time
from typing import Any, Callable
import uuid

from win_gui_agent.logging_config import get_logger, scrub_secrets

_log = get_logger("core.events")


@dataclass(frozen=True)
class Event:
    """Structured domain event carrying topic, payload, timestamp, and correlation ID."""

    topic: str
    payload: dict[str, Any] = field(default_factory=dict)
    correlation_id: str = ""
    source: str = "core"
    event_id: str = field(default_factory=lambda: f"evt_{uuid.uuid4().hex[:10]}")
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


EventListener = Callable[[Event], None]


class EventBus:
    """Thread-safe pub/sub bus with bounded scrubbed history and isolated listener execution."""

    def __init__(self, max_history: int = 500) -> None:
        self._lock = threading.RLock()
        self._subscribers: dict[str, list[EventListener]] = {}
        self._history: deque[Event] = deque(maxlen=max(50, int(max_history)))

    def subscribe(self, topic: str, listener: EventListener) -> Callable[[], None]:
        """Subscribe to an exact topic, prefix ('task.*'), or wildcard ('*'). Returns an unsubscribe callable."""
        key = topic.strip() or "*"
        with self._lock:
            self._subscribers.setdefault(key, []).append(listener)

        def _unsubscribe() -> None:
            with self._lock:
                listeners = self._subscribers.get(key)
                if listeners and listener in listeners:
                    listeners.remove(listener)

        return _unsubscribe

    def _matching_listeners(self, topic: str) -> list[EventListener]:
        with self._lock:
            out: list[EventListener] = []
            for pattern, listeners in self._subscribers.items():
                if pattern == "*" or pattern == topic:
                    out.extend(listeners)
                elif pattern.endswith(".*") and topic.startswith(pattern[:-1]):
                    out.extend(listeners)
            return out

    def publish(
        self,
        topic: str,
        payload: dict[str, Any] | None = None,
        *,
        correlation_id: str = "",
        source: str = "core",
    ) -> Event:
        safe_payload = scrub_secrets(dict(payload or {}))
        evt = Event(
            topic=topic.strip(),
            payload=safe_payload,
            correlation_id=correlation_id,
            source=source,
        )
        with self._lock:
            self._history.append(evt)
        for fn in self._matching_listeners(evt.topic):
            try:
                fn(evt)
            except Exception as exc:  # noqa: BLE001
                _log.warning(
                    "event_listener_failed",
                    extra={"data": {"topic": evt.topic, "error": str(exc)}},
                )
        return evt

    def recent(self, limit: int = 100, *, topic_prefix: str = "", correlation_id: str = "") -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._history)
        if topic_prefix:
            items = [e for e in items if e.topic.startswith(topic_prefix)]
        if correlation_id:
            items = [e for e in items if e.correlation_id == correlation_id]
        return [e.to_dict() for e in items[-max(1, int(limit)) :]]

    def clear_history(self) -> None:
        with self._lock:
            self._history.clear()
