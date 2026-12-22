# -*- coding: utf-8 -*-
"""Plugin Architecture: manifest, permissions, lifecycle, subprocess isolation for untrusted plugins, and built-in plugins."""
from __future__ import annotations

from abc import ABC, abstractmethod
import csv
from dataclasses import dataclass, field
from enum import StrEnum
import importlib.metadata
import json
import pathlib
import re
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Any
import urllib.parse

from win_gui_agent.core.observability import AuditLogger
from win_gui_agent.errors import PathNotAllowedError, PluginError, PolicyDeniedError


class PluginPermission(StrEnum):
    READ_FILES = "read_files"
    WRITE_FILES = "write_files"
    DATABASE_READ = "database_read"
    DATABASE_WRITE = "database_write"
    NETWORK = "network"
    UI_AUTOMATION = "ui_automation"
    OCR = "ocr"


@dataclass
class PluginManifest:
    """Declarative metadata and requested permissions for a plugin."""

    name: str
    version: str = "1.0.0"
    description: str = ""
    author: str = "WinGuiAgent"
    trusted: bool = True
    permissions: list[PluginPermission] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    timeout_s: float = 15.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "author": self.author,
            "trusted": self.trusted,
            "permissions": [str(p) for p in self.permissions],
            "actions": list(self.actions),
            "timeout_s": self.timeout_s,
        }


class BasePlugin(ABC):
    """Standard plugin contract with explicit lifecycle hooks."""

    manifest: PluginManifest

    def __init__(self) -> None:
        self._initialized = False
        self._context: dict[str, Any] = {}

    def initialize(self, context: dict[str, Any] | None = None) -> None:
        self._context = dict(context or {})
        self._initialized = True

    def shutdown(self) -> None:
        self._initialized = False

    def health(self) -> dict[str, Any]:
        return {"ok": self._initialized, "plugin": self.manifest.name, "version": self.manifest.version}

    @abstractmethod
    def execute(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class IsolatedPluginRunner(BasePlugin):
    """Executes untrusted plugin scripts in an isolated child process with stripped env and strict timeout.

    Protocol:
    - Receives JSON object `{"action": str, "params": dict}` on stdin.
    - Prints a single JSON object response on stdout.
    - Runs with `python -I` and minimal env so host API keys/tokens are never exposed.
    """

    def __init__(self, manifest: PluginManifest, script_path: str | pathlib.Path) -> None:
        super().__init__()
        manifest.trusted = False
        self.manifest = manifest
        self.script_path = pathlib.Path(script_path).resolve()

    def initialize(self, context: dict[str, Any] | None = None) -> None:
        if not self.script_path.is_file():
            raise PluginError(f"Script de plugin isolado nao encontrado: {self.script_path}")
        super().initialize(context)

    def execute(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self.script_path.is_file():
            raise PluginError(f"Script de plugin isolado ausente: {self.script_path}")
        payload = json.dumps({"action": action, "params": params}, ensure_ascii=False)
        safe_env = {
            "PYTHONNOUSERSITE": "1",
            "PYTHONIOENCODING": "utf-8",
            "WGA_PLUGIN_ISOLATED": "1",
            "WGA_PLUGIN_NAME": self.manifest.name,
        }
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(self.script_path)],
                input=payload,
                capture_output=True,
                text=True,
                timeout=max(1.0, float(self.manifest.timeout_s)),
                env=safe_env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise PluginError(
                f"Plugin isolado '{self.manifest.name}' excedeu timeout ({self.manifest.timeout_s}s).",
                details={"plugin": self.manifest.name, "action": action},
            ) from exc

        if proc.returncode != 0:
            raise PluginError(
                f"Plugin isolado '{self.manifest.name}' falhou (exit={proc.returncode}): {proc.stderr.strip()[:300]}",
                details={"plugin": self.manifest.name, "returncode": proc.returncode},
            )
        raw_out = (proc.stdout or "").strip()
        if not raw_out:
            return {"ok": True, "isolated": True}
        try:
            parsed = json.loads(raw_out)
        except json.JSONDecodeError as exc:
            raise PluginError(
                f"Plugin isolado '{self.manifest.name}' retornou JSON invalido.",
                details={"stdout_preview": raw_out[:200]},
            ) from exc
        if not isinstance(parsed, dict):
            return {"ok": True, "result": parsed, "isolated": True}
        parsed.setdefault("isolated", True)
        return parsed


# ---------------------------------------------------------------------------
# Built-in Real Production Plugins (pure Python 3.11 stdlib)
# ---------------------------------------------------------------------------


class ExcelCsvPlugin(BasePlugin):
    """Reads, summarizes, and writes CSV/TSV tabular files used by Excel and ERP exports."""

    manifest = PluginManifest(
        name="excel_csv",
        version="2.0.0",
        description="Leitura, inspecao e exportacao de planilhas CSV/TSV (compativel com Excel).",
        permissions=[PluginPermission.READ_FILES, PluginPermission.WRITE_FILES],
        actions=["read_csv", "write_csv", "summarize_csv"],
    )

    def _check_path(self, raw_path: str) -> pathlib.Path:
        p = pathlib.Path(raw_path).resolve()
        allowed_roots: list[pathlib.Path] = self._context.get("allowed_roots") or []
        if allowed_roots:
            for root in allowed_roots:
                try:
                    p.relative_to(pathlib.Path(root).resolve())
                    return p
                except ValueError:
                    continue
            raise PathNotAllowedError(f"Caminho fora dos diretorios permitidos para plugin excel_csv: {p}")
        return p

    def execute(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        act = action.strip().lower()
        if act == "read_csv":
            p = self._check_path(str(params["path"]))
            delim = str(params.get("delimiter") or ",")
            max_rows = max(1, int(params.get("max_rows", 200)))
            with p.open("r", encoding="utf-8", newline="") as fh:
                reader = csv.DictReader(fh, delimiter=delim)
                rows = [dict(r) for _, r in zip(range(max_rows), reader)]
                return {"ok": True, "path": str(p), "columns": list(reader.fieldnames or []), "row_count": len(rows), "rows": rows}
        if act == "write_csv":
            p = self._check_path(str(params["path"]))
            rows = list(params.get("rows") or [])
            columns = list(params.get("columns") or (list(rows[0].keys()) if rows and isinstance(rows[0], dict) else []))
            if not columns:
                raise PluginError("Parametro 'columns' ou linhas com dicionarios obrigatorio para write_csv.")
            delim = str(params.get("delimiter") or ",")
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=columns, delimiter=delim)
                writer.writeheader()
                for row in rows:
                    writer.writerow({c: row.get(c, "") for c in columns})
            return {"ok": True, "path": str(p), "rows_written": len(rows), "columns": columns}
        if act == "summarize_csv":
            res = self.execute("read_csv", {"path": params["path"], "delimiter": params.get("delimiter", ","), "max_rows": 5000})
            return {
                "ok": True,
                "path": res["path"],
                "columns": res["columns"],
                "row_count": res["row_count"],
                "sample": res["rows"][:5],
            }
        raise PluginError(f"Acao '{action}' nao suportada pelo plugin excel_csv.")


class SqliteDatabasePlugin(BasePlugin):
    """Read-only SQLite inspection plugin with strict SELECT-only query guard."""

    manifest = PluginManifest(
        name="sqlite_db",
        version="2.0.0",
        description="Inspecao segura somente-leitura de bancos SQLite (tabelas, contagem e SELECT).",
        permissions=[PluginPermission.DATABASE_READ],
        actions=["list_tables", "query_readonly"],
    )

    _FORBIDDEN_SQL = re.compile(
        r"\b(?:INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|PRAGMA|VACUUM|TRUNCATE)\b",
        re.IGNORECASE,
    )

    def execute(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        db_path = pathlib.Path(str(params["db_path"])).resolve()
        if not db_path.is_file():
            raise PluginError(f"Banco SQLite nao encontrado: {db_path}")
        act = action.strip().lower()
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            if act == "list_tables":
                rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
                return {"ok": True, "db_path": str(db_path), "tables": [str(r["name"]) for r in rows]}
            if act == "query_readonly":
                sql = str(params.get("sql") or "").strip()
                if not sql.lower().startswith("select") or self._FORBIDDEN_SQL.search(sql) or ";" in sql.rstrip(";"):
                    raise PolicyDeniedError("Plugin sqlite_db permite apenas consultas SELECT simples somente-leitura.")
                sql_params = list(params.get("params") or [])
                limit = max(1, min(500, int(params.get("limit", 100))))
                cur = conn.execute(sql, sql_params)
                rows = [dict(r) for r in cur.fetchmany(limit)]
                return {"ok": True, "row_count": len(rows), "rows": rows}
        finally:
            conn.close()
        raise PluginError(f"Acao '{action}' nao suportada pelo plugin sqlite_db.")


class BrowserUrlPlugin(BasePlugin):
    """Validates and parses web URLs and checks domain allowlists for browser automation."""

    manifest = PluginManifest(
        name="browser_url",
        version="2.0.0",
        description="Validacao de URLs, extracao de parametros e controle de dominios permitidos para navegadores.",
        permissions=[PluginPermission.UI_AUTOMATION],
        actions=["parse_url", "check_allowlist"],
    )

    def execute(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        url = str(params.get("url") or "").strip()
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise PluginError(f"URL invalida ou esquema nao permitido: {url!r}")
        act = action.strip().lower()
        if act == "parse_url":
            return {
                "ok": True,
                "scheme": parsed.scheme,
                "host": parsed.hostname or "",
                "port": parsed.port,
                "path": parsed.path or "/",
                "query": urllib.parse.parse_qs(parsed.query),
            }
        if act == "check_allowlist":
            allowed = [str(d).strip().lower() for d in (params.get("allowed_domains") or []) if str(d).strip()]
            host = (parsed.hostname or "").lower()
            ok = any(host == d or host.endswith("." + d) for d in allowed) if allowed else False
            return {"ok": True, "host": host, "allowed": ok, "allowed_domains": allowed}
        raise PluginError(f"Acao '{action}' nao suportada pelo plugin browser_url.")


class OcrPatternPlugin(BasePlugin):
    """Extracts structured business patterns (dates, BRL values, emails, IDs) from OCR text."""

    manifest = PluginManifest(
        name="ocr_patterns",
        version="2.0.0",
        description="Extracao estruturada de datas, valores monetarios, emails e chaves de texto OCR.",
        permissions=[PluginPermission.OCR],
        actions=["extract_entities"],
    )

    _EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
    _DATE_RE = re.compile(r"\b(?:\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})\b")
    _BRL_RE = re.compile(r"R\$\s*\d{1,3}(?:\.\d{3})*(?:,\d{2})?")
    _NUM_ID_RE = re.compile(r"\b(?:NF|PED|OS|DOC)[-#]?\d{3,12}\b", re.IGNORECASE)

    def execute(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        if action.strip().lower() != "extract_entities":
            raise PluginError(f"Acao '{action}' nao suportada pelo plugin ocr_patterns.")
        text = str(params.get("text") or "")
        return {
            "ok": True,
            "emails": sorted(set(self._EMAIL_RE.findall(text))),
            "dates": sorted(set(self._DATE_RE.findall(text))),
            "currency_brl": sorted(set(self._BRL_RE.findall(text))),
            "document_ids": sorted(set(self._NUM_ID_RE.findall(text))),
        }


@dataclass
class _RegisteredPlugin:
    plugin: BasePlugin
    enabled: bool = True
    loaded_at: float = field(default_factory=time.time)
    execution_count: int = 0
    last_error: str = ""


class PluginManager:
    """Manages plugin registration, permissions, enable/disable lifecycle, discovery, and audited execution."""

    def __init__(
        self,
        *,
        allowed_permissions: set[PluginPermission] | None = None,
        context: dict[str, Any] | None = None,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._plugins: dict[str, _RegisteredPlugin] = {}
        self.allowed_permissions: set[PluginPermission] = (
            set(allowed_permissions)
            if allowed_permissions is not None
            else {
                PluginPermission.READ_FILES,
                PluginPermission.WRITE_FILES,
                PluginPermission.DATABASE_READ,
                PluginPermission.UI_AUTOMATION,
                PluginPermission.OCR,
            }
        )
        self._context = dict(context or {})
        self.audit_logger = audit_logger or AuditLogger()

    def register(self, plugin: BasePlugin, *, enabled: bool = True) -> None:
        name = plugin.manifest.name.strip()
        if not name:
            raise PluginError("Plugin precisa declarar manifest.name.")
        with self._lock:
            plugin.initialize(self._context)
            self._plugins[name] = _RegisteredPlugin(plugin=plugin, enabled=enabled)
        self.audit_logger.record("plugins", "plugin_registered", actor="plugin_manager", details=plugin.manifest.to_dict())

    def register_untrusted_script(self, manifest: PluginManifest, script_path: str | pathlib.Path, *, enabled: bool = True) -> None:
        runner = IsolatedPluginRunner(manifest, script_path)
        self.register(runner, enabled=enabled)

    def unregister(self, name: str) -> bool:
        with self._lock:
            reg = self._plugins.pop(name, None)
        if reg is None:
            return False
        reg.plugin.shutdown()
        return True

    def set_enabled(self, name: str, enabled: bool) -> bool:
        with self._lock:
            reg = self._plugins.get(name)
            if reg is None:
                return False
            reg.enabled = bool(enabled)
        self.audit_logger.record(
            "plugins",
            "plugin_toggled",
            actor="plugin_manager",
            details={"plugin": name, "enabled": bool(enabled)},
        )
        return True

    def discover_entry_points(self, group: str = "win_gui_agent.plugins") -> list[str]:
        loaded: list[str] = []
        try:
            eps = importlib.metadata.entry_points(group=group)
        except Exception:
            return loaded
        for ep in eps:
            try:
                cls_or_factory = ep.load()
                plugin = cls_or_factory() if callable(cls_or_factory) else cls_or_factory
                if isinstance(plugin, BasePlugin):
                    self.register(plugin)
                    loaded.append(plugin.manifest.name)
            except Exception as exc:
                self.audit_logger.record(
                    "plugins",
                    "plugin_discovery_error",
                    actor="plugin_manager",
                    status="warning",
                    details={"entry_point": ep.name, "error": str(exc)},
                )
        return loaded

    def list_plugins(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    **reg.plugin.manifest.to_dict(),
                    "enabled": reg.enabled,
                    "execution_count": reg.execution_count,
                    "last_error": reg.last_error,
                    "health": reg.plugin.health(),
                }
                for reg in self._plugins.values()
            ]

    def execute(self, plugin_name: str, action: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            reg = self._plugins.get(plugin_name)
        if reg is None:
            raise PluginError(f"Plugin nao encontrado: {plugin_name!r}")
        if not reg.enabled:
            raise PolicyDeniedError(f"Plugin '{plugin_name}' esta desabilitado.")

        # Enforce declared plugin permissions against allowed_permissions
        missing = [p for p in reg.plugin.manifest.permissions if p not in self.allowed_permissions]
        if missing:
            raise PolicyDeniedError(
                f"Plugin '{plugin_name}' requer permissoes nao autorizadas: {[str(p) for p in missing]}",
                details={"plugin": plugin_name, "missing_permissions": [str(p) for p in missing]},
            )
        if reg.plugin.manifest.actions and action not in reg.plugin.manifest.actions:
            raise PluginError(f"Acao '{action}' nao declarada no manifesto do plugin '{plugin_name}'.")

        try:
            result = reg.plugin.execute(action, dict(params or {}))
            with self._lock:
                reg.execution_count += 1
                reg.last_error = ""
            self.audit_logger.record(
                "plugins",
                "plugin_executed",
                actor="plugin_manager",
                details={"plugin": plugin_name, "action": action, "trusted": reg.plugin.manifest.trusted},
            )
            return result
        except Exception as exc:
            with self._lock:
                reg.last_error = str(exc)
            self.audit_logger.record(
                "plugins",
                "plugin_error",
                actor="plugin_manager",
                status="error",
                details={"plugin": plugin_name, "action": action, "error": str(exc)},
            )
            raise

    def shutdown_all(self) -> None:
        with self._lock:
            items = list(self._plugins.values())
            self._plugins.clear()
        for reg in items:
            try:
                reg.plugin.shutdown()
            except Exception:
                pass


def create_default_plugin_manager(
    *,
    context: dict[str, Any] | None = None,
    audit_logger: AuditLogger | None = None,
) -> PluginManager:
    """Create a PluginManager preloaded with the 4 standard production plugins."""
    pm = PluginManager(context=context, audit_logger=audit_logger)
    pm.register(ExcelCsvPlugin())
    pm.register(SqliteDatabasePlugin())
    pm.register(BrowserUrlPlugin())
    pm.register(OcrPatternPlugin())
    return pm
