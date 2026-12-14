# -*- coding: utf-8 -*-
"""Structured JSON logging with session/trace correlation and automatic secret scrubbing (never writes to stdout)."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import datetime
import json
import logging
from logging.handlers import RotatingFileHandler
import pathlib
import re
import sys
from typing import Any, Iterator
import uuid

session_id_var: ContextVar[str] = ContextVar("wga_session_id", default="default")
trace_id_var: ContextVar[str] = ContextVar("wga_trace_id", default="")
action_var: ContextVar[str] = ContextVar("wga_action", default="")

_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "credential",
    "cookie",
)

_SECRET_TEXT_PATTERNS = [
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]+", re.IGNORECASE), r"\1***"),
    (re.compile(r"(-password\s+)(\S+)", re.IGNORECASE), r"\1***"),
    (re.compile(r"((?:password|passwd|secret|token|api_key)\s*[=:]\s*)([^\s,;\"']+)", re.IGNORECASE), r"\1***"),
]


def scrub_text(text: str) -> str:
    out = str(text)
    for pat, repl in _SECRET_TEXT_PATTERNS:
        out = pat.sub(repl, out)
    return out


def scrub_secrets(obj: Any) -> Any:
    """Recursively mask secret fields and credential patterns before logging or reporting."""
    if isinstance(obj, dict):
        if obj.get("secret") is True and "text" in obj:
            cleaned = {k: ("***" if k == "text" else scrub_secrets(v)) for k, v in obj.items()}
            return cleaned
        out: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(part in kl for part in _SENSITIVE_KEY_PARTS):
                out[k] = "***" if v not in (None, "", False) else v
            else:
                out[k] = scrub_secrets(v)
        return out
    if isinstance(obj, list):
        return [scrub_secrets(x) for x in obj]
    if isinstance(obj, tuple):
        return tuple(scrub_secrets(x) for x in obj)
    if isinstance(obj, str):
        return scrub_text(obj)
    return obj


class JsonLogFormatter(logging.Formatter):
    """Formats log records as single-line UTF-8 JSON with correlation context and scrubbed payloads."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.datetime.fromtimestamp(record.created, tz=datetime.timezone.utc).isoformat(timespec="milliseconds")
        entry: dict[str, Any] = {
            "ts": ts,
            "level": record.levelname,
            "logger": record.name,
            "message": scrub_text(record.getMessage()),
            "session_id": getattr(record, "session_id", None) or session_id_var.get(),
        }
        tid = getattr(record, "trace_id", None) or trace_id_var.get()
        if tid:
            entry["trace_id"] = tid
        act = getattr(record, "action", None) or action_var.get()
        if act:
            entry["action"] = act
        extra_data = getattr(record, "data", None)
        if extra_data is not None:
            entry["data"] = scrub_secrets(extra_data)
        if record.exc_info:
            entry["exception"] = scrub_text(self.formatException(record.exc_info))
        return json.dumps(entry, ensure_ascii=False)


class TextLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        sid = getattr(record, "session_id", None) or session_id_var.get()
        tid = getattr(record, "trace_id", None) or trace_id_var.get()
        ctx = f"{sid}/{tid}" if tid else sid
        msg = scrub_text(record.getMessage())
        return f"[{record.levelname}] [{ctx}] {record.name}: {msg}"


def get_logger(name: str = "win_gui_agent") -> logging.Logger:
    logger = logging.getLogger(name if name.startswith("win_gui_agent") else f"win_gui_agent.{name}")
    return logger


def configure_logging(
    *,
    level: str = "INFO",
    json_format: bool = True,
    log_file: str | pathlib.Path | None = None,
    enable_stderr: bool = True,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 3,
) -> logging.Logger:
    """Configure the root `win_gui_agent` logger safely (strictly stderr/file, NEVER stdout)."""
    root = logging.getLogger("win_gui_agent")
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    root.propagate = False

    # Close and clear existing handlers to avoid duplicates across re-configures
    for h in list(root.handlers):
        try:
            h.close()
        except Exception:  # noqa: BLE001
            pass
        root.removeHandler(h)

    formatter: logging.Formatter = JsonLogFormatter() if json_format else TextLogFormatter()

    if enable_stderr:
        sh = logging.StreamHandler(stream=sys.stderr)
        sh.setFormatter(formatter)
        root.addHandler(sh)

    if log_file is not None:
        lp = pathlib.Path(log_file).resolve()
        lp.parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(lp, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8")
        fh.setFormatter(JsonLogFormatter())
        root.addHandler(fh)

    if not root.handlers:
        root.addHandler(logging.NullHandler())

    return root


@contextmanager
def log_context(
    *,
    session_id: str | None = None,
    trace_id: str | None = None,
    action: str | None = None,
) -> Iterator[str]:
    """Bind correlation IDs for the duration of a request or GUI action."""
    eff_trace = trace_id or uuid.uuid4().hex[:10]
    t_s = session_id_var.set(session_id) if session_id is not None else None
    t_t = trace_id_var.set(eff_trace)
    t_a = action_var.set(action) if action is not None else None
    try:
        yield eff_trace
    finally:
        trace_id_var.reset(t_t)
        if t_s is not None:
            session_id_var.reset(t_s)
        if t_a is not None:
            action_var.reset(t_a)


# Attach NullHandler by default so importing WinGuiAgent produces zero unsolicited output.
logging.getLogger("win_gui_agent").addHandler(logging.NullHandler())
