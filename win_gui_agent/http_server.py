# -*- coding: utf-8 -*-
"""Modular localhost HTTP server extracted from daemon.py (re-exported by daemon.py for compatibility)."""
from __future__ import annotations

import atexit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import pathlib
import signal
import threading
from typing import Any, Callable, TYPE_CHECKING
import urllib.parse

from win_gui_agent.errors import serialize_error
from win_gui_agent.logging_config import get_logger, log_context
from win_gui_agent.viewer import LIVE_HTML

_log = get_logger("http_server")

if TYPE_CHECKING:
    from win_gui_agent.daemon import SessionManager


class _ReuseThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def create_http_server(
    manager: "SessionManager",
    *,
    host: str = "127.0.0.1",
    port: int = 18765,
) -> _ReuseThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer backed by SessionManager."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            _log.debug("http_access", extra={"data": {"message": format % args}})

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            data = self.rfile.read(length).decode("utf-8")
            return json.loads(data) if data.strip() else {}

        def _send_bytes(self, status: int, content_type: str, data: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            try:
                parsed = urllib.parse.urlparse(self.path)
                path_only = parsed.path
                qs = urllib.parse.parse_qs(parsed.query)
                sess_name = qs.get("session", ["default"])[0]

                if path_only in ("/", "/index.html"):
                    self._send_bytes(200, "text/html; charset=utf-8", LIVE_HTML.encode("utf-8"))
                    return
                if path_only == "/sessions":
                    self._send_json(200, manager.list_sessions())
                    return

                controller = manager.get(sess_name)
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
                if path_only.startswith("/shots/"):
                    fname = pathlib.Path(urllib.parse.unquote(path_only[len("/shots/") :])).name
                    shot_file = controller.out_dir / fname
                    if shot_file.is_file() and shot_file.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif"):
                        ext = shot_file.suffix.lower()
                        ctype = "image/png" if ext == ".png" else ("image/gif" if ext == ".gif" else "image/jpeg")
                        self._send_bytes(200, ctype, shot_file.read_bytes())
                        return
                    self._send_json(404, {"error": f"Screenshot nao encontrado: {fname}"})
                    return
                if path_only.startswith("/video/"):
                    fname = pathlib.Path(urllib.parse.unquote(path_only[len("/video/") :])).name
                    vid_file = controller.out_dir / fname
                    if vid_file.is_file() and vid_file.suffix.lower() in (".gif", ".mp4"):
                        ctype = "image/gif" if vid_file.suffix.lower() == ".gif" else "video/mp4"
                        self._send_bytes(200, ctype, vid_file.read_bytes())
                        return
                    self._send_json(404, {"error": f"Video nao encontrado: {fname}"})
                    return
                self._send_json(404, {"error": f"Unknown GET path: {self.path}"})
            except Exception as exc:  # noqa: BLE001
                status, err_body = serialize_error(exc)
                self._send_json(status, err_body)

        def do_POST(self) -> None:  # noqa: N802
            try:
                payload = self._read_json()
                if self.path == "/sessions":
                    self._send_json(200, manager.list_sessions())
                    return
                if self.path == "/diff-sessions":
                    self._send_json(200, manager.diff_sessions(payload))
                    return
                if self.path == "/prune":
                    self._send_json(200, manager.prune(payload))
                    return
                if self.path == "/compare-builds":
                    from win_gui_agent.compare_builds import compare_builds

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

                controller = manager.get(payload.get("session"))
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

    server = _ReuseThreadingHTTPServer((host, port), Handler)
    return server


def serve(port: int, out_dir: str | pathlib.Path, host: str = "127.0.0.1") -> None:
    from win_gui_agent.daemon import SessionManager

    manager = SessionManager(base_out_dir=out_dir)
    atexit.register(lambda: manager.cleanup_all(close_workers=True))
    server = create_http_server(manager, host=host, port=port)

    def _sig_handler(_signum, _frame):
        manager.cleanup_all(close_workers=True)
        threading.Thread(target=server.shutdown, daemon=True).start()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _sig_handler)
        except Exception:  # noqa: BLE001
            pass

    print(json.dumps({"listening": f"http://{host}:{port}", "out_dir": str(manager.base_out_dir)}), flush=True)
    try:
        server.serve_forever()
    finally:
        manager.cleanup_all(close_workers=True)
        server.server_close()
