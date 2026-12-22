# -*- coding: utf-8 -*-
"""Controlled Smart Memory: short-term working memory + persistent SQLite knowledge store.

Enforces:
- Parameterized SQLite queries (no SQL injection)
- Secret scrubbing & exclusion of password fields
- Mandatory precondition validation before strategy reuse
- TTL expiration & bounded entries per application
- Explicit user inspection and deletion APIs
"""
from __future__ import annotations

from dataclasses import dataclass, field
import difflib
import json
import pathlib
import sqlite3
import tempfile
import threading
import time
from typing import Any
import uuid

from win_gui_agent.core.contracts import UIElement, UIStateSnapshot
from win_gui_agent.logging_config import scrub_secrets, scrub_text


@dataclass
class MemoryEntry:
    """Single persisted memory record for an app, element, action outcome, or strategy."""

    entry_id: str
    app_name: str
    kind: str  # "episode" | "element" | "strategy_success" | "strategy_failure" | "error"
    summary: str
    payload: dict[str, Any] = field(default_factory=dict)
    preconditions: list[str] = field(default_factory=list)
    window_title: str = ""
    confidence: float = 0.8
    created_at: float = field(default_factory=time.time)
    expires_at: float = 0.0
    similarity: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "app_name": self.app_name,
            "kind": self.kind,
            "summary": self.summary,
            "payload": self.payload,
            "preconditions": list(self.preconditions),
            "window_title": self.window_title,
            "confidence": round(self.confidence, 3),
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "similarity": round(self.similarity, 3),
        }


class WorkingMemory:
    """Short-term per-task working memory cleared automatically when tasks finish."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}

    def set(self, task_id: str, key: str, value: Any) -> None:
        with self._lock:
            self._tasks.setdefault(task_id, {})[key] = scrub_secrets(value)

    def get(self, task_id: str, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._tasks.get(task_id, {}).get(key, default)

    def get_all(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            return dict(self._tasks.get(task_id, {}))

    def clear_task(self, task_id: str) -> None:
        with self._lock:
            self._tasks.pop(task_id, None)


class SmartMemoryStore:
    """Controlled persistent memory backed by SQLite + in-memory WorkingMemory."""

    def __init__(
        self,
        db_path: str | pathlib.Path | None = None,
        *,
        enabled: bool = True,
        default_ttl_days: int = 30,
        max_entries_per_app: int = 500,
        require_precondition_match: bool = True,
    ) -> None:
        self.enabled = bool(enabled)
        self.default_ttl_s = max(60.0, float(default_ttl_days) * 86400.0)
        self.max_entries_per_app = max(10, int(max_entries_per_app))
        self.require_precondition_match = bool(require_precondition_match)
        self.working = WorkingMemory()

        if db_path is None:
            p = pathlib.Path(tempfile.gettempdir()) / "win_gui_agent" / "memory.sqlite3"
        else:
            p = pathlib.Path(db_path)
        if str(p) != ":memory:":
            p.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = str(p)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memory_entries (
                    entry_id TEXT PRIMARY KEY,
                    app_name TEXT NOT NULL,
                    window_title TEXT NOT NULL DEFAULT '',
                    kind TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    preconditions_json TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.8,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mem_app_kind ON memory_entries(app_name, kind);
                CREATE INDEX IF NOT EXISTS idx_mem_expires ON memory_entries(expires_at);
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def record(
        self,
        *,
        app_name: str,
        kind: str,
        summary: str,
        payload: dict[str, Any] | None = None,
        preconditions: list[str] | None = None,
        window_title: str = "",
        confidence: float = 0.8,
        ttl_s: float | None = None,
    ) -> MemoryEntry | None:
        if not self.enabled:
            return None
        now = time.time()
        eff_ttl = self.default_ttl_s if ttl_s is None else max(1.0, float(ttl_s))
        clean_summary = scrub_text(str(summary or ""))
        clean_payload = scrub_secrets(dict(payload or {}))
        # Never persist raw password values
        for forbidden in ("password", "senha", "secret", "api_key", "token"):
            if forbidden in clean_payload:
                clean_payload[forbidden] = "***"
        entry = MemoryEntry(
            entry_id=f"mem_{uuid.uuid4().hex[:12]}",
            app_name=(app_name or "unknown").strip().lower(),
            window_title=scrub_text(window_title or ""),
            kind=kind.strip().lower(),
            summary=clean_summary,
            payload=clean_payload,
            preconditions=[str(p) for p in (preconditions or [])],
            confidence=max(0.0, min(1.0, float(confidence))),
            created_at=now,
            expires_at=now + eff_ttl,
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO memory_entries (
                    entry_id, app_name, window_title, kind, summary,
                    payload_json, preconditions_json, confidence, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.entry_id,
                    entry.app_name,
                    entry.window_title,
                    entry.kind,
                    entry.summary,
                    json.dumps(entry.payload, ensure_ascii=False),
                    json.dumps(entry.preconditions, ensure_ascii=False),
                    entry.confidence,
                    entry.created_at,
                    entry.expires_at,
                ),
            )
            self._enforce_cap_locked(entry.app_name)
            self._conn.commit()
        return entry

    def _enforce_cap_locked(self, app_name: str) -> None:
        row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM memory_entries WHERE app_name = ?",
            (app_name,),
        ).fetchone()
        cnt = int(row["cnt"]) if row else 0
        if cnt > self.max_entries_per_app:
            excess = cnt - self.max_entries_per_app
            self._conn.execute(
                """
                DELETE FROM memory_entries
                WHERE entry_id IN (
                    SELECT entry_id FROM memory_entries
                    WHERE app_name = ?
                    ORDER BY created_at ASC
                    LIMIT ?
                )
                """,
                (app_name, excess),
            )

    def record_element(self, app_name: str, window_title: str, element: UIElement) -> MemoryEntry | None:
        if element.is_password:
            return None
        return self.record(
            app_name=app_name,
            window_title=window_title,
            kind="element",
            summary=f"{element.control_type} '{element.name}' (auto_id={element.automation_id})",
            payload={
                "element_id": element.element_id,
                "name": element.name,
                "control_type": element.control_type,
                "automation_id": element.automation_id,
                "class_name": element.cls,
            },
            preconditions=[f"app:{app_name.lower()}"],
            confidence=element.confidence,
        )

    def record_strategy(
        self,
        *,
        app_name: str,
        window_title: str,
        goal: str,
        strategy: str,
        succeeded: bool,
        details: dict[str, Any] | None = None,
        preconditions: list[str] | None = None,
    ) -> MemoryEntry | None:
        pre = list(preconditions or [])
        if app_name and f"app:{app_name.lower()}" not in pre:
            pre.append(f"app:{app_name.lower()}")
        return self.record(
            app_name=app_name,
            window_title=window_title,
            kind="strategy_success" if succeeded else "strategy_failure",
            summary=f"{goal} :: {strategy}",
            payload={"goal": goal, "strategy": strategy, **(details or {})},
            preconditions=pre,
            confidence=0.9 if succeeded else 0.7,
        )

    def prune_expired(self) -> int:
        now = time.time()
        with self._lock:
            cur = self._conn.execute("DELETE FROM memory_entries WHERE expires_at <= ?", (now,))
            self._conn.commit()
            return int(cur.rowcount or 0)

    def _row_to_entry(self, row: sqlite3.Row) -> MemoryEntry:
        return MemoryEntry(
            entry_id=str(row["entry_id"]),
            app_name=str(row["app_name"]),
            window_title=str(row["window_title"]),
            kind=str(row["kind"]),
            summary=str(row["summary"]),
            payload=json.loads(row["payload_json"] or "{}"),
            preconditions=json.loads(row["preconditions_json"] or "[]"),
            confidence=float(row["confidence"]),
            created_at=float(row["created_at"]),
            expires_at=float(row["expires_at"]),
        )

    @staticmethod
    def validate_preconditions(preconditions: list[str], snapshot: UIStateSnapshot | None) -> bool:
        """Verify that stored strategy preconditions still hold in the current observed UI state."""
        if not preconditions:
            return True
        if snapshot is None:
            return False
        for cond in preconditions:
            c = cond.strip()
            low = c.lower()
            if low.startswith("app:"):
                expected = low.split(":", 1)[1].strip()
                if expected and expected not in snapshot.app_name.lower():
                    return False
            elif low.startswith("window:"):
                expected = low.split(":", 1)[1].strip()
                if expected and expected not in snapshot.window_title.lower():
                    return False
            elif low.startswith("element:"):
                expected = low.split(":", 1)[1].strip()
                names = {e.name.lower() for e in snapshot.elements} | {e.automation_id.lower() for e in snapshot.elements}
                if expected and expected not in names:
                    return False
        return True

    def search_similar(
        self,
        query: str,
        *,
        app_name: str | None = None,
        kinds: list[str] | None = None,
        snapshot: UIStateSnapshot | None = None,
        limit: int = 8,
        min_similarity: float = 0.2,
    ) -> list[MemoryEntry]:
        """Search non-expired memory entries by lexical similarity and enforce precondition checks when enabled."""
        if not self.enabled:
            return []
        self.prune_expired()
        now = time.time()
        sql = "SELECT * FROM memory_entries WHERE expires_at > ?"
        params: list[Any] = [now]
        if app_name:
            sql += " AND app_name = ?"
            params.append(app_name.strip().lower())
        if kinds:
            placeholders = ",".join("?" for _ in kinds)
            sql += f" AND kind IN ({placeholders})"
            params.extend(k.strip().lower() for k in kinds)
        sql += " ORDER BY created_at DESC LIMIT 200"

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()

        q_low = (query or "").strip().lower()
        q_tokens = set(q_low.split())
        scored: list[MemoryEntry] = []
        for row in rows:
            entry = self._row_to_entry(row)
            if self.require_precondition_match and snapshot is not None:
                if not self.validate_preconditions(entry.preconditions, snapshot):
                    continue
            hay = f"{entry.app_name} {entry.window_title} {entry.summary}".lower()
            if not q_low:
                sim = 1.0
            else:
                hay_tokens = set(hay.split())
                overlap = q_tokens & hay_tokens
                jaccard = len(overlap) / max(1, len(q_tokens | hay_tokens))
                sub_bonus = 0.35 if q_low in hay else 0.0
                seq_ratio = difflib.SequenceMatcher(None, q_low, hay[: max(len(q_low) * 2, 120)]).ratio()
                if not overlap and sub_bonus == 0.0 and seq_ratio < 0.45:
                    sim = 0.0
                else:
                    sim = min(1.0, max(seq_ratio, jaccard) + sub_bonus)
            if sim >= min_similarity:
                entry.similarity = sim
                scored.append(entry)

        scored.sort(key=lambda e: (e.similarity * e.confidence, e.created_at), reverse=True)
        return scored[: max(1, int(limit))]

    def list_entries(self, *, app_name: str | None = None, limit: int = 50) -> list[MemoryEntry]:
        self.prune_expired()
        now = time.time()
        sql = "SELECT * FROM memory_entries WHERE expires_at > ?"
        params: list[Any] = [now]
        if app_name:
            sql += " AND app_name = ?"
            params.append(app_name.strip().lower())
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, int(limit)))
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def delete_entry(self, entry_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memory_entries WHERE entry_id = ?", (entry_id,))
            self._conn.commit()
            return int(cur.rowcount or 0) > 0

    def clear_app(self, app_name: str) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memory_entries WHERE app_name = ?", (app_name.strip().lower(),))
            self._conn.commit()
            return int(cur.rowcount or 0)

    def clear_all(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memory_entries")
            self._conn.commit()
            return int(cur.rowcount or 0)

    def stats(self) -> dict[str, Any]:
        self.prune_expired()
        now = time.time()
        with self._lock:
            total = int(self._conn.execute("SELECT COUNT(*) FROM memory_entries WHERE expires_at > ?", (now,)).fetchone()[0])
            by_kind_rows = self._conn.execute(
                "SELECT kind, COUNT(*) AS cnt FROM memory_entries WHERE expires_at > ? GROUP BY kind",
                (now,),
            ).fetchall()
            apps_rows = self._conn.execute(
                "SELECT app_name, COUNT(*) AS cnt FROM memory_entries WHERE expires_at > ? GROUP BY app_name ORDER BY cnt DESC LIMIT 10",
                (now,),
            ).fetchall()
        return {
            "enabled": self.enabled,
            "db_path": self.db_path,
            "total_entries": total,
            "by_kind": {str(r["kind"]): int(r["cnt"]) for r in by_kind_rows},
            "by_app": {str(r["app_name"]): int(r["cnt"]) for r in apps_rows},
            "require_precondition_match": self.require_precondition_match,
        }
