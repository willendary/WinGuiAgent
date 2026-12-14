# -*- coding: utf-8 -*-
"""Hardened localhost HTTP server for WinGuiAgent: Bearer auth, anti-CSRF/Origin/Host checks, payload bounds & path containment."""
from __future__ import annotations

import atexit
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import pathlib
import secrets
import signal
import threading
import time
from typing import Any, Callable, TYPE_CHECKING
import urllib.parse

from win_gui_agent.config import WinGuiSettings
from win_gui_agent.errors import (
    InvalidArgumentError,
    PayloadTooLargeError,
    PolicyDeniedError,
    UnauthorizedError,
    UnsupportedMediaTypeError,
    serialize_error,
)
from win_gui_agent.logging_config import get_logger, log_context
from win_gui_agent.security import SecurityPolicy
from win_gui_agent.viewer import LIVE_HTML

if TYPE_CHECKING:
    from win_gui_agent.daemon import SessionManager

_log = get_logger("http_server")
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


class _ReuseThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    auth_token: str = ""


def _extract_host_only(host_header: str) -> str:
    h = host_header.strip().lower()
    if not h:
        return ""
    if h.startswith("["):
        end = h.find("]")
        return h[: end + 1] if end != -1 else h
    return h.split(":", 1)[0]


def _is_origin_allowed(origin: str, port: int, extra_allowed: set[str]) -> bool:
    orig = origin.strip().rstrip("/").lower()
    if not orig:
        return True
    if orig in extra_allowed:
        return True
    parsed = urllib.parse.urlparse(orig)
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        return False
    return parsed.port == int(port)


def create_http_server(
    manager: "SessionManager",
    *,
    host: str = "127.0.0.1",
    port: int = 18765,
    auth_token: str | None = None,
    max_body_bytes: int = 2 * 1024 * 1024,
    enforce_write_containment: bool = True,
    allowed_origins: set[str] | None = None,
) -> _ReuseThreadingHTTPServer:
    """Create a hardened ThreadingHTTPServer backed by SessionManager."""
    eff_host = (host or "127.0.0.1").strip()
    is_loopback = eff_host.lower() in _LOOPBACK_HOSTS
    eff_token = (auth_token or "").strip()
    if not is_loopback and not eff_token:
        eff_token = secrets.token_urlsafe(24)
        _log.warning("non_loopback_bind_ephemeral_token_generated", extra={"data": {"host": eff_host, "port": port}})

    extra_origins = {o.strip().rstrip("/").lower() for o in (allowed_origins or set()) if o.strip()}
    body_limit = max(1024, int(max_body_bytes))
    stop_streams_evt = threading.Event()
    bound_port_box = [int(port)]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            _log.debug("http_access", extra={"data": {"message": format % args}})

        def _send_security_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")

        def _drain_small_body(self) -> None:
            """Drain small unread POST bodies before closing on early 4xx errors to avoid Windows TCP RST."""
            if getattr(self, "_body_consumed", False):
                return
            try:
                cl = int((self.headers.get("Content-Length") or "0").strip() or "0")
                if 0 < cl <= 65536:
                    self.rfile.read(cl)
                    self._body_consumed = True
            except Exception:  # noqa: BLE001
                pass

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            if status >= 400:
                self._drain_small_body()
            raw = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return

        def _send_bytes(self, status: int, content_type: str, data: bytes) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return

        def _check_host_and_origin(self, *, is_mutation: bool) -> None:
            if is_loopback:
                host_hdr = self.headers.get("Host", "")
                if host_hdr:
                    h_only = _extract_host_only(host_hdr)
                    if h_only not in _LOOPBACK_HOSTS:
                        raise PolicyDeniedError(
                            f"Host header nao autorizado em bind local (protecao DNS rebinding): {host_hdr!r}",
                            details={"host": host_hdr},
                        )
            origin_hdr = self.headers.get("Origin", "")
            if is_mutation and origin_hdr:
                if not _is_origin_allowed(origin_hdr, bound_port_box[0], extra_origins):
                    raise PolicyDeniedError(
                        f"Origin externo bloqueado (protecao CSRF): {origin_hdr!r}",
                        details={"origin": origin_hdr},
                    )

        def _check_auth(self, qs: dict[str, list[str]] | None = None, *, allow_query_token: bool = False) -> None:
            if not eff_token:
                return
            supplied = ""
            auth_hdr = self.headers.get("Authorization", "")
            if auth_hdr.lower().startswith("bearer "):
                supplied = auth_hdr[7:].strip()
            elif self.headers.get("X-WinGuiAgent-Token"):
                supplied = self.headers.get("X-WinGuiAgent-Token", "").strip()
            elif allow_query_token and qs and qs.get("token"):
                supplied = qs["token"][0].strip()
            if not supplied or not hmac.compare_digest(supplied, eff_token):
                raise UnauthorizedError(
                    "Autenticacao obrigatoria: informe Authorization: Bearer <token>.",
                    hint="Configure WINGUI_AUTH_TOKEN ou passe --auth-token no cliente.",
                )

        def _read_json(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length")
            if raw_len is None or not raw_len.strip():
                length = 0
            else:
                try:
                    length = int(raw_len.strip())
                except ValueError as exc:
                    raise InvalidArgumentError(f"Header Content-Length invalido: {raw_len!r}") from exc
                if length < 0:
                    raise InvalidArgumentError("Header Content-Length negativo.")
            if length > body_limit:
                raise PayloadTooLargeError(
                    f"Payload excede limite maximo de {body_limit} bytes (recebido {length}).",
                    details={"max_body_bytes": body_limit, "received_bytes": length},
                )
            if length > 0:
                ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if ctype != "application/json":
                    raise UnsupportedMediaTypeError(
                        f"Content-Type deve ser 'application/json' (recebido {ctype or 'ausente'!r}).",
                        hint="Envie o cabecalho 'Content-Type: application/json' para protecao anti-CSRF.",
                    )
                raw = self.rfile.read(length)
                self._body_consumed = True
                try:
                    data = raw.decode("utf-8")
                    parsed = json.loads(data) if data.strip() else {}
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise InvalidArgumentError(f"JSON invalido no corpo da requisicao: {exc}") from exc
                if not isinstance(parsed, dict):
                    raise InvalidArgumentError("Corpo JSON deve ser um objeto ({...}).")
                return parsed
            return {}

        def _enforce_write_paths(self, path: str, payload: dict[str, Any], default_root: pathlib.Path) -> None:
            if not enforce_write_containment:
                return
            pol = manager.policy
            if path == "/approve-baseline" and payload.get("baseline"):
                pol.validate_write_path(str(payload["baseline"]), default_root=default_root, enforce_containment=True)
            elif path == "/export-scenario" and payload.get("out_path"):
                pol.validate_write_path(str(payload["out_path"]), default_root=default_root, enforce_containment=True)
            elif path in ("/diff", "/diff-sessions") and payload.get("out_path"):
                pol.validate_write_path(str(payload["out_path"]), default_root=default_root, enforce_containment=True)
            elif path == "/compare-builds":
                if payload.get("out_dir"):
                    pol.validate_write_path(str(payload["out_dir"]), default_root=manager.base_out_dir, enforce_containment=True)
                if payload.get("junit_path"):
                    pol.validate_write_path(str(payload["junit_path"]), default_root=manager.base_out_dir, enforce_containment=True)

        def do_GET(self) -> None:  # noqa: N802
            try:
                parsed = urllib.parse.urlparse(self.path)
                path_only = parsed.path
                qs = urllib.parse.parse_qs(parsed.query)
                self._check_host_and_origin(is_mutation=False)

                if path_only in ("/", "/index.html", "/viewer"):
                    self._send_bytes(200, "text/html; charset=utf-8", LIVE_HTML.encode("utf-8"))
                    return

                allow_qs_tok = path_only in ("/live.jpg", "/stream.mjpeg") or path_only.startswith(("/shots/", "/video/"))
                self._check_auth(qs, allow_query_token=allow_qs_tok)

                sess_name = qs.get("session", ["default"])[0]
                with log_context(session_id=sess_name, action=f"GET {path_only}"):
                    if path_only == "/sessions":
                        self._send_json(200, manager.list_sessions())
                        return

                    # Read-only GET must NOT create phantom sessions on arbitrary ?session= strings
                    controller = manager.get(sess_name, create=False)
                    if path_only == "/health":
                        self._send_json(200, controller.health())
                        return
                    if path_only == "/windows":
                        all_flag = qs.get("all", ["0"])[0] in ("1", "true", "yes")
                        self._send_json(200, controller.list_windows({"all": all_flag}))
                        return
                    if path_only == "/events":
                        self._send_json(200, controller.events_snapshot())
                        return
                    if path_only == "/perf":
                        self._send_json(200, controller.perf_summary())
                        return
                    if path_only == "/live.jpg":
                        try:
                            max_w = int(qs.get("max_w", ["1080"])[0])
                        except ValueError:
                            max_w = 1080
                        som = qs.get("som", ["0"])[0] in ("1", "true", "yes")
                        self._send_bytes(200, "image/jpeg", controller.live_frame(max_w=max_w, som=som))
                        return
                    if path_only == "/stream.mjpeg":
                        try:
                            max_w = int(qs.get("max_w", ["1080"])[0])
                        except ValueError:
                            max_w = 1080
                        try:
                            fps = max(0.5, min(15.0, float(qs.get("fps", ["4"])[0])))
                        except ValueError:
                            fps = 4.0
                        try:
                            max_frames = int(qs.get("max_frames", ["0"])[0])
                        except ValueError:
                            max_frames = 0
                        som = qs.get("som", ["0"])[0] in ("1", "true", "yes")
                        interval = 1.0 / fps
                        boundary = "wgaframe"
                        self.send_response(200)
                        self.send_header("Content-Type", f"multipart/x-mixed-replace; boundary={boundary}")
                        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                        self.send_header("Pragma", "no-cache")
                        self._send_security_headers()
                        self.end_headers()
                        sent = 0
                        while not stop_streams_evt.is_set():
                            t0 = time.monotonic()
                            try:
                                jpg = controller.live_frame(max_w=max_w, som=som)
                                header = (
                                    f"--{boundary}\r\n"
                                    f"Content-Type: image/jpeg\r\n"
                                    f"Content-Length: {len(jpg)}\r\n\r\n"
                                ).encode("ascii")
                                self.wfile.write(header)
                                self.wfile.write(jpg)
                                self.wfile.write(b"\r\n")
                                self.wfile.flush()
                            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                                break
                            except Exception:  # noqa: BLE001
                                break
                            sent += 1
                            if max_frames > 0 and sent >= max_frames:
                                break
                            rem = interval - (time.monotonic() - t0)
                            if rem > 0 and stop_streams_evt.wait(rem):
                                break
                        return
                    if path_only.startswith("/shots/"):
                        raw_sub = urllib.parse.unquote(path_only[len("/shots/") :])
                        if "/" in raw_sub or "\\" in raw_sub or ".." in raw_sub:
                            raise PolicyDeniedError(f"Caminho de screenshot invalido: {raw_sub!r}")
                        shot_file = (controller.out_dir / raw_sub).resolve()
                        shot_file.relative_to(controller.out_dir.resolve())
                        if shot_file.is_file() and shot_file.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif"):
                            ext = shot_file.suffix.lower()
                            ctype = "image/png" if ext == ".png" else ("image/gif" if ext == ".gif" else "image/jpeg")
                            self._send_bytes(200, ctype, shot_file.read_bytes())
                            return
                        self._send_json(404, {"error": f"Screenshot nao encontrado: {raw_sub}"})
                        return
                    if path_only.startswith("/video/"):
                        raw_sub = urllib.parse.unquote(path_only[len("/video/") :])
                        if "/" in raw_sub or "\\" in raw_sub or ".." in raw_sub:
                            raise PolicyDeniedError(f"Caminho de video invalido: {raw_sub!r}")
                        vid_file = (controller.out_dir / raw_sub).resolve()
                        vid_file.relative_to(controller.out_dir.resolve())
                        if vid_file.is_file() and vid_file.suffix.lower() in (".gif", ".mp4"):
                            ctype = "image/gif" if vid_file.suffix.lower() == ".gif" else "video/mp4"
                            self._send_bytes(200, ctype, vid_file.read_bytes())
                            return
                        self._send_json(404, {"error": f"Video nao encontrado: {raw_sub}"})
                        return
                    self._send_json(404, {"error": f"Unknown GET path: {self.path}"})
            except Exception as exc:  # noqa: BLE001
                status, err_body = serialize_error(exc)
                self._send_json(status, err_body)

        def do_DELETE(self) -> None:  # noqa: N802
            try:
                parsed = urllib.parse.urlparse(self.path)
                path_only = parsed.path
                self._check_host_and_origin(is_mutation=True)
                self._check_auth()
                if path_only.startswith("/sessions/"):
                    sess_name = urllib.parse.unquote(path_only[len("/sessions/") :]).strip()
                    if not sess_name:
                        raise InvalidArgumentError("Nome da sessao obrigatorio em DELETE /sessions/<nome>.")
                    manager.policy.check_action("stop", {"session": sess_name})
                    res = manager.close_session(sess_name)
                    self._send_json(200, {"closed": True, "session": sess_name, **res})
                    return
                self._send_json(404, {"error": f"Unknown DELETE path: {self.path}"})
            except Exception as exc:  # noqa: BLE001
                status, err_body = serialize_error(exc)
                self._send_json(status, err_body)

        def do_POST(self) -> None:  # noqa: N802
            try:
                self._check_host_and_origin(is_mutation=True)
                self._check_auth()
                payload = self._read_json()
                sess_name = str(payload.get("session") or "default")

                with log_context(session_id=sess_name, action=f"POST {self.path}"):
                    if self.path == "/sessions":
                        self._send_json(200, manager.list_sessions())
                        return
                    if self.path == "/diff-sessions":
                        self._enforce_write_paths(self.path, payload, manager.base_out_dir)
                        self._send_json(200, manager.diff_sessions(payload))
                        return
                    if self.path == "/prune":
                        self._send_json(200, manager.prune(payload))
                        return
                    if self.path == "/compare-builds":
                        manager.policy.check_action("compare_builds", payload)
                        self._enforce_write_paths(self.path, payload, manager.base_out_dir)
                        from win_gui_agent.compare_builds import compare_builds

                        if "old_exe" not in payload or "new_exe" not in payload or "scenario" not in payload:
                            raise InvalidArgumentError("Parametros 'old_exe', 'new_exe' e 'scenario' sao obrigatorios.")
                        res = compare_builds(
                            old_exe=str(payload["old_exe"]),
                            new_exe=str(payload["new_exe"]),
                            scenario=payload["scenario"],
                            out_dir=payload.get("out_dir") or (manager.base_out_dir / "compare_builds"),
                            max_diff_ratio=float(payload.get("max_diff_ratio", 0.01)),
                            max_shift_px=int(payload.get("max_shift_px", 1)),
                            min_ssim=float(payload["min_ssim"]) if payload.get("min_ssim") is not None else 0.97,
                            variables=payload.get("vars") or payload.get("variables"),
                            junit_path=payload.get("junit_path"),
                        )
                        self._send_json(200, res)
                        return

                    # Only /start and /attach may allocate new named sessions (or bind remote/Windows Sandbox)
                    allow_create = self.path in ("/start", "/attach")
                    if self.path in ("/start", "/attach") and payload.get("remote_url"):
                        controller = manager.attach_remote_session(
                            sess_name,
                            str(payload["remote_url"]),
                            auth_token=str(payload.get("auth_token") or ""),
                            remote_session=str(payload.get("remote_session") or "default"),
                        )
                    elif self.path == "/start" and str(payload.get("sandbox") or "").strip().lower() in (
                        "windows_sandbox",
                        "wsb",
                    ):
                        controller = manager.prepare_windows_sandbox_session(sess_name, payload)
                    else:
                        controller = manager.get(sess_name, create=allow_create)
                    self._enforce_write_paths(self.path, payload, controller.out_dir)

                    routes: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
                        "/start": controller.start,
                        "/attach": controller.attach,
                        "/windows": controller.list_windows,
                        "/inspect": controller.inspect,
                        "/screenshot": controller.screenshot,
                        "/crop": controller.crop,
                        "/click": controller.click,
                        "/hover": controller.hover,
                        "/drag": controller.drag,
                        "/scroll": controller.scroll,
                        "/type": controller.type_text,
                        "/key": controller.key,
                        "/menu": controller.menu,
                        "/window": controller.window,
                        "/select": controller.select_option,
                        "/checkbox": controller.set_checkbox,
                        "/table": controller.read_table,
                        "/file-dialog": controller.file_dialog,
                        "/clipboard": controller.clipboard,
                        "/ocr": controller.ocr,
                        "/find-image": controller.find_image,
                        "/diff": controller.diff,
                        "/lint": controller.lint,
                        "/responsive-audit": controller.responsive_audit,
                        "/a11y-audit": controller.a11y_audit,
                        "/perf": controller.perf_summary,
                        "/approve-baseline": controller.approve_baseline,
                        "/wait": controller.wait,
                        "/assert": controller.assert_state,
                        "/query": controller.query,
                        "/export-scenario": controller.export_scenario,
                        "/batch": controller.batch,
                    }
                    if self.path in routes:
                        self._send_json(200, routes[self.path](payload))
                        return
                    if self.path == "/crash":
                        self._send_json(200, controller.crash_check())
                        return
                    if self.path == "/madexcept":
                        self._send_json(200, controller.madexcept())
                        return
                    if self.path == "/stop":
                        res = controller.stop(payload)
                        res["shutdown"] = bool(payload.get("shutdown_daemon", False))
                        self._send_json(200, res)
                        if payload.get("shutdown_daemon"):
                            manager.cleanup_all(close_workers=True)
                            threading.Thread(target=server.shutdown, daemon=True).start()
                        return
                    self._send_json(404, {"error": f"Unknown POST path: {self.path}"})
            except Exception as exc:  # noqa: BLE001
                status, err_body = serialize_error(exc)
                self._send_json(status, err_body)

    server = _ReuseThreadingHTTPServer((eff_host, port), Handler)
    bound_port_box[0] = int(server.server_address[1])
    server.auth_token = eff_token
    server.stop_streams = stop_streams_evt.set  # type: ignore[attr-defined]
    orig_shutdown = server.shutdown

    def _shutdown_with_streams() -> None:
        stop_streams_evt.set()
        orig_shutdown()

    server.shutdown = _shutdown_with_streams  # type: ignore[method-assign]
    return server


def serve(
    port: int = 18765,
    out_dir: str | pathlib.Path = ".",
    *,
    host: str = "127.0.0.1",
    auth_token: str | None = None,
    security_mode: str | None = None,
    max_sessions: int | None = None,
    max_body_bytes: int | None = None,
    allowed_write_roots: list[str] | None = None,
    enforce_write_containment: bool = True,
) -> None:
    from win_gui_agent.daemon import SessionManager

    settings = WinGuiSettings.load(
        cli_overrides={
            "host": host,
            "port": port,
            "auth_token": auth_token,
            "security_mode": security_mode,
            "max_sessions": max_sessions,
            "max_body_bytes": max_body_bytes,
            "allowed_write_roots": allowed_write_roots,
        }
    )
    policy = SecurityPolicy.from_mode(
        settings.security_mode,
        allowed_write_roots=settings.allowed_write_roots,
        allowed_executables=settings.allowed_executables,
        redact_passwords_in_images=settings.redact_passwords_in_images,
    )
    manager = SessionManager(base_out_dir=out_dir, max_sessions=settings.max_sessions, policy=policy)
    atexit.register(lambda: manager.cleanup_all(close_workers=True))
    server = create_http_server(
        manager,
        host=settings.host,
        port=settings.port,
        auth_token=settings.auth_token or None,
        max_body_bytes=settings.max_body_bytes,
        enforce_write_containment=enforce_write_containment,
    )

    def _sig_handler(_signum, _frame):
        manager.cleanup_all(close_workers=True)
        threading.Thread(target=server.shutdown, daemon=True).start()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _sig_handler)
        except Exception:  # noqa: BLE001
            pass

    print(
        json.dumps(
            {
                "listening": f"http://{settings.host}:{settings.port}",
                "out_dir": str(manager.base_out_dir),
                "auth_required": bool(server.auth_token),
                "security_mode": str(policy.mode),
            }
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    finally:
        manager.cleanup_all(close_workers=True)
        server.server_close()
