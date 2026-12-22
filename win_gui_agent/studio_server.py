# -*- coding: utf-8 -*-
"""Hardened localhost HTTP server for WinGuiAgent Studio Web UI and Autonomous Platform REST API."""
from __future__ import annotations

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import pathlib
import secrets
import signal
from typing import Any
import urllib.parse

from win_gui_agent.errors import (
    InvalidArgumentError,
    PayloadTooLargeError,
    PolicyDeniedError,
    UnauthorizedError,
    UnsupportedMediaTypeError,
    serialize_error,
)
from win_gui_agent.platform import WinGuiPlatform
from win_gui_agent.studio_ui import STUDIO_HTML

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


class _StudioHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    auth_token: str = ""
    platform: WinGuiPlatform


def _extract_host(host_header: str) -> str:
    h = (host_header or "").strip().lower()
    if not h:
        return ""
    if h.startswith("["):
        end = h.find("]")
        return h[: end + 1] if end != -1 else h
    return h.split(":", 1)[0]


def _is_origin_allowed(origin: str, port: int, *, host_header: str = "", preview_mode: bool = False) -> bool:
    orig = (origin or "").strip().rstrip("/").lower()
    if not orig:
        return True
    parsed = urllib.parse.urlparse(orig)
    if parsed.scheme not in ("http", "https"):
        return False
    orig_host = (parsed.hostname or "").lower()
    if preview_mode and host_header:
        req_host = _extract_host(host_header)
        if req_host and orig_host == req_host:
            return True
    if orig_host not in ("127.0.0.1", "localhost", "::1"):
        return False
    return parsed.port in (int(port), None) if preview_mode else parsed.port == int(port)


def create_studio_server(
    platform: WinGuiPlatform | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 18766,
    auth_token: str = "",
    max_body_bytes: int = 1 * 1024 * 1024,
    preview_mode: bool = False,
) -> _StudioHTTPServer:
    """Create a hardened ThreadingHTTPServer serving WinGuiAgent Studio UI and /api/studio/* endpoints."""
    plat = platform or WinGuiPlatform()
    eff_host = (host or "127.0.0.1").strip()
    is_loopback = eff_host.lower() in _LOOPBACK_HOSTS
    eff_token = (auth_token or "").strip()
    if not is_loopback and not eff_token and not preview_mode:
        eff_token = secrets.token_urlsafe(24)

    body_limit = max(1024, int(max_body_bytes))
    bound_port_box = [int(port)]

    class StudioHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_sec_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            if not preview_mode:
                self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:;",
            )

        def _send_json(
            self,
            status: int,
            body: dict[str, Any],
            *,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            raw = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            for hk, hv in (extra_headers or {}).items():
                self.send_header(hk, hv)
            self._send_sec_headers()
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, html_text: str) -> None:
            raw = html_text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self._send_sec_headers()
            self.end_headers()
            self.wfile.write(raw)

        def _check_security(self, *, is_mutation: bool) -> None:
            host_hdr = self.headers.get("X-Forwarded-Host") or self.headers.get("Host", "")
            if is_loopback and not preview_mode:
                if host_hdr and _extract_host(host_hdr) not in _LOOPBACK_HOSTS:
                    raise PolicyDeniedError(f"Host header bloqueado: {host_hdr!r}")
            if is_mutation:
                origin = self.headers.get("Origin", "")
                if origin and not _is_origin_allowed(
                    origin,
                    bound_port_box[0],
                    host_header=host_hdr,
                    preview_mode=preview_mode,
                ):
                    raise PolicyDeniedError(f"Origin externo bloqueado (CSRF): {origin!r}")
            if eff_token:
                auth_hdr = self.headers.get("Authorization", "")
                supplied = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
                if not supplied or not hmac.compare_digest(supplied, eff_token):
                    raise UnauthorizedError("Token Bearer ausente ou invalido.")

        def _read_json(self) -> dict[str, Any]:
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype and ctype != "application/json":
                raise UnsupportedMediaTypeError(f"Content-Type deve ser application/json (recebido {ctype!r}).")
            cl = int((self.headers.get("Content-Length") or "0").strip() or "0")
            if cl > body_limit:
                raise PayloadTooLargeError(f"Corpo excede limite ({body_limit} bytes).")
            if cl <= 0:
                return {}
            raw = self.rfile.read(cl).decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError as exc:
                raise InvalidArgumentError(f"JSON invalido: {exc}") from exc
            if not isinstance(parsed, dict):
                raise InvalidArgumentError("Payload JSON deve ser um objeto.")
            return parsed

        def do_HEAD(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            try:
                self._check_security(is_mutation=False)
                if path in ("/", "/studio"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self._send_sec_headers()
                    self.end_headers()
                    return
                if path == "/health":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self._send_sec_headers()
                    self.end_headers()
                    return
                self.send_response(404)
                self._send_sec_headers()
                self.end_headers()
            except Exception as exc:
                status, _ = serialize_error(exc)
                self.send_response(status)
                self._send_sec_headers()
                self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                if path in ("/", "/studio"):
                    self._check_security(is_mutation=False)
                    self._send_html(STUDIO_HTML)
                    return

                self._check_security(is_mutation=False)

                if path == "/api/studio/dashboard":
                    self._send_json(200, plat.get_dashboard_data())
                    return
                if path == "/api/studio/monitor":
                    sid = qs.get("session_id", [None])[0]
                    self._send_json(200, plat.get_monitor_data(sid))
                    return
                if path == "/api/studio/tasks":
                    limit = int(qs.get("limit", ["50"])[0])
                    tasks = [t.to_dict() for t in plat.orchestrator.list_tasks(limit=limit)]
                    self._send_json(200, {"tasks": tasks})
                    return
                if path.startswith("/api/studio/tasks/") and path.endswith("/diagnose"):
                    tid = urllib.parse.unquote(path[len("/api/studio/tasks/") : -len("/diagnose")]).strip("/")
                    self._send_json(200, plat.orchestrator.diagnose_task(tid))
                    return
                if path.startswith("/api/studio/tasks/") and path.endswith("/export"):
                    tid = urllib.parse.unquote(path[len("/api/studio/tasks/") : -len("/export")]).strip("/")
                    task = plat.orchestrator.get_task(tid)
                    if task is None:
                        self._send_json(404, {"error": f"Tarefa nao encontrada: {tid}"})
                        return
                    safe_tid = "".join(ch for ch in tid if ch.isalnum() or ch in ("-", "_")) or "task"
                    report = {
                        "task": task.to_dict(),
                        "diagnostics": plat.orchestrator.diagnose_task(tid),
                        "audit_events": plat.audit_logger.query(limit=200, task_id=tid),
                        "bus_events": plat.event_bus.recent(limit=200, correlation_id=task.correlation_id),
                    }
                    self._send_json(
                        200,
                        report,
                        extra_headers={"Content-Disposition": f'attachment; filename="{safe_tid}_report.json"'},
                    )
                    return
                if path.startswith("/api/studio/tasks/"):
                    tid = urllib.parse.unquote(path[len("/api/studio/tasks/") :]).strip("/")
                    task = plat.orchestrator.get_task(tid)
                    if task is None:
                        self._send_json(404, {"error": f"Tarefa nao encontrada: {tid}"})
                        return
                    self._send_json(200, task.to_dict())
                    return
                if path == "/api/studio/approvals":
                    items = [a.to_dict() for a in plat.approval_manager.list_all()]
                    self._send_json(200, {"approvals": items})
                    return
                if path == "/api/studio/settings":
                    self._send_json(200, plat.get_safe_settings())
                    return
                if path == "/api/studio/plugins":
                    self._send_json(200, {"plugins": plat.plugins.list_plugins()})
                    return
                if path == "/api/studio/memory":
                    q = qs.get("q", [""])[0]
                    entries = [e.to_dict() for e in (plat.memory.search_similar(q, limit=25) if q else plat.memory.list_entries(limit=25))]
                    self._send_json(200, {"stats": plat.memory.stats(), "entries": entries})
                    return
                if path == "/api/studio/audit":
                    limit = int(qs.get("limit", ["50"])[0])
                    self._send_json(200, {"events": plat.audit_logger.query(limit=limit)})
                    return
                if path == "/api/studio/events":
                    limit = int(qs.get("limit", ["50"])[0])
                    topic_prefix = qs.get("topic_prefix", [""])[0]
                    correlation_id = qs.get("correlation_id", [""])[0]
                    self._send_json(
                        200,
                        {
                            "events": plat.event_bus.recent(
                                limit=limit,
                                topic_prefix=topic_prefix,
                                correlation_id=correlation_id,
                            )
                        },
                    )
                    return
                if path == "/health":
                    self._send_json(200, {"ok": True, "backend": plat.adapter.backend_name, "status": plat.core.status()})
                    return

                self._send_json(404, {"error": f"Rota nao encontrada: {path}"})
            except Exception as exc:
                status, payload = serialize_error(exc)
                self._send_json(status, payload)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            try:
                self._check_security(is_mutation=True)
                body = self._read_json()

                if path == "/api/studio/plan":
                    goal = str(body.get("goal") or "").strip()
                    plan = plat.orchestrator.plan_task(goal, session_id=body.get("session_id"))
                    self._send_json(200, {"ok": True, "plan": plan.to_dict()})
                    return

                if path == "/api/studio/run":
                    goal = str(body.get("goal") or "").strip()
                    task = plat.orchestrator.start_task(
                        goal,
                        session_id=body.get("session_id"),
                        background=bool(body.get("background", False)),
                    )
                    self._send_json(200, {"ok": True, "task": task.to_dict()})
                    return

                if path.startswith("/api/studio/tasks/") and path.endswith("/cancel"):
                    tid = urllib.parse.unquote(path[len("/api/studio/tasks/") : -len("/cancel")]).strip("/")
                    ok = plat.orchestrator.cancel_task(tid, reason=str(body.get("reason") or "Cancelado pelo usuario"))
                    self._send_json(200 if ok else 404, {"ok": ok, "task_id": tid})
                    return

                if path.startswith("/api/studio/approvals/") and path.endswith("/decide"):
                    aid = urllib.parse.unquote(path[len("/api/studio/approvals/") : -len("/decide")]).strip("/")
                    decision, task = plat.orchestrator.decide_approval(
                        aid,
                        approved=bool(body.get("approved", False)),
                        decided_by=str(body.get("decided_by") or "human"),
                        comment=str(body.get("comment") or ""),
                        resume=bool(body.get("resume", True)),
                    )
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "decision": decision.to_dict(),
                            "task": task.to_dict() if task is not None else None,
                        },
                    )
                    return

                if path == "/api/studio/monitor/spawn":
                    app = str(body.get("app") or "notepad")
                    if hasattr(plat.adapter, "spawn_app"):
                        sid = plat.adapter.spawn_app(app, title=body.get("title"), focus=True)
                        self._send_json(200, {"ok": True, "session_id": sid})
                        return
                    res = plat.adapter.execute_action("open_app", {"app": app})
                    self._send_json(200, {"ok": True, **res})
                    return

                if path == "/api/studio/monitor/inject-failure":
                    if not hasattr(plat.adapter, "inject_failure_state"):
                        raise InvalidArgumentError("Injecao de falhas disponivel apenas no modo virtual_sandbox.")
                    sid = body.get("session_id") or None
                    rename_raw = body.get("rename_element")
                    rename_pair: tuple[str, str] | None = None
                    if isinstance(rename_raw, (list, tuple)) and len(rename_raw) == 2:
                        rename_pair = (str(rename_raw[0]), str(rename_raw[1]))
                    plat.adapter.inject_failure_state(
                        sid,
                        responsive=body.get("responsive") if "responsive" in body else None,
                        unexpected_dialog=body.get("unexpected_dialog") if "unexpected_dialog" in body else None,
                        rename_element=rename_pair,
                        lose_focus=bool(body.get("lose_focus", False)),
                    )
                    plat.perception.invalidate_cache()
                    plat.audit_logger.record(
                        "sandbox",
                        "inject_failure",
                        actor="studio_user",
                        details={"session_id": sid or "active", "unexpected_dialog": body.get("unexpected_dialog")},
                    )
                    self._send_json(200, {"ok": True, "monitor": plat.get_monitor_data(sid)})
                    return

                if path == "/api/studio/settings":
                    updated = plat.update_settings(body)
                    self._send_json(200, {"ok": True, "settings": updated})
                    return

                if path.startswith("/api/studio/plugins/") and path.endswith("/toggle"):
                    pname = urllib.parse.unquote(path[len("/api/studio/plugins/") : -len("/toggle")]).strip("/")
                    ok = plat.plugins.set_enabled(pname, bool(body.get("enabled", True)))
                    self._send_json(200 if ok else 404, {"ok": ok, "plugin": pname})
                    return

                if path.startswith("/api/studio/plugins/") and path.endswith("/execute"):
                    pname = urllib.parse.unquote(path[len("/api/studio/plugins/") : -len("/execute")]).strip("/")
                    res = plat.plugins.execute(pname, str(body.get("action") or ""), dict(body.get("params") or {}))
                    self._send_json(200, {"ok": True, "result": res})
                    return

                if path == "/api/studio/memory/clear":
                    app_name = body.get("app_name")
                    deleted = plat.memory.clear_app(str(app_name)) if app_name else plat.memory.clear_all()
                    self._send_json(200, {"ok": True, "deleted": deleted})
                    return

                self._send_json(404, {"error": f"Rota POST nao encontrada: {path}"})
            except Exception as exc:
                status, payload = serialize_error(exc)
                self._send_json(status, payload)

    srv = _StudioHTTPServer((eff_host, int(port)), StudioHandler)
    bound_port_box[0] = int(srv.server_address[1])
    srv.auth_token = eff_token
    srv.platform = plat
    return srv


def serve_studio(
    *,
    host: str = "127.0.0.1",
    port: int = 18766,
    auth_token: str = "",
    platform: WinGuiPlatform | None = None,
    workspace_dir: str | pathlib.Path | None = None,
    preview_mode: bool = False,
) -> None:
    """Start the WinGuiAgent Studio HTTP server blocking until interrupted."""
    plat = platform or WinGuiPlatform(workspace_root=workspace_dir)
    if preview_mode:
        ws = getattr(plat.adapter, "workspace_root", None)
        if ws is not None:
            sample = pathlib.Path(ws) / "temporario.txt"
            if not sample.exists():
                sample.parent.mkdir(parents=True, exist_ok=True)
                sample.write_text("Arquivo temporario de demonstracao.\n", encoding="utf-8")

    srv = create_studio_server(
        plat,
        host=host,
        port=port,
        auth_token=auth_token,
        preview_mode=preview_mode,
    )
    actual_port = srv.server_address[1]

    def _handle_term(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, _handle_term)
    except (ValueError, OSError):
        pass

    print(f"WinGuiAgent Studio running at http://{host}:{actual_port}/studio", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        srv.platform.shutdown()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WinGuiAgent Autonomous Studio HTTP Server")
    parser.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "3000")))
    parser.add_argument("--auth-token", default=os.environ.get("WINGUI_STUDIO_TOKEN", ""))
    parser.add_argument("--workspace", default=os.environ.get("WINGUI_WORKSPACE", ""), help="Workspace directory")
    parser.add_argument("--preview", action="store_true", help="Enable iframe/proxy preview mode")
    args = parser.parse_args(argv)
    serve_studio(
        host=args.host,
        port=args.port,
        auth_token=args.auth_token,
        workspace_dir=args.workspace or None,
        preview_mode=bool(args.preview or os.environ.get("WINGUI_STUDIO_PREVIEW") == "1"),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
