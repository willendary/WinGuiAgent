# -*- coding: utf-8 -*-
"""Transparent HTTP proxy session controller for remote WinGuiAgent daemons (Windows Sandbox / VM / LAN)."""
from __future__ import annotations

import json
import pathlib
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from win_gui_agent.errors import InvalidArgumentError, WinGuiError
from win_gui_agent.sandboxes.windows_sandbox import WindowsSandboxProvider
from win_gui_agent.win32_backend import capture_placeholder_frame


def _validate_base_url(url: str) -> str:
    raw = (url or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise InvalidArgumentError(f"URL remota invalida (esperado http:// ou https://): {url!r}")
    return raw


class RemoteSessionController:
    """Proxies all GuiSessionController methods over authenticated HTTP to a remote/Windows Sandbox daemon."""

    def __init__(
        self,
        remote_url: str,
        *,
        out_dir: str | pathlib.Path,
        auth_token: str = "",
        remote_session: str = "default",
        sandbox_provider: WindowsSandboxProvider | None = None,
        timeout_s: float = 180.0,
    ) -> None:
        self.remote_url = _validate_base_url(remote_url)
        self.out_dir = pathlib.Path(out_dir).resolve()
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.auth_token = (auth_token or "").strip()
        self.remote_session = (remote_session or "default").strip() or "default"
        self.sandbox_provider = sandbox_provider
        self.timeout_s = float(timeout_s)
        self._closed = False

    def _headers(self, *, is_json: bool = False) -> dict[str, str]:
        h: dict[str, str] = {}
        if is_json:
            h["Content-Type"] = "application/json"
        if self.auth_token:
            h["Authorization"] = f"Bearer {self.auth_token}"
        return h

    def _get_json(self, path: str, query: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
        qs_dict = {"session": self.remote_session, **(query or {})}
        qs = urllib.parse.urlencode(qs_dict)
        url = f"{self.remote_url}{path}?{qs}"
        req = urllib.request.Request(url, headers=self._headers(is_json=False), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - scheme validated in __init__
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise WinGuiError(
                f"Erro remoto HTTP {exc.code} em GET {path}: {body}",
                details={"remote_url": self.remote_url, "status": exc.code},
            ) from exc

    def _post_json(self, path: str, payload: dict[str, Any] | None = None, timeout: float | None = None) -> dict[str, Any]:
        body_dict = dict(payload or {})
        body_dict["session"] = self.remote_session
        # Strip host-only routing fields before forwarding to remote daemon
        for host_only in ("remote_url", "auth_token", "live_preview", "open_preview", "live_fps"):
            body_dict.pop(host_only, None)
        url = f"{self.remote_url}{path}"
        data = json.dumps(body_dict).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=self._headers(is_json=True), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout_s) as resp:  # nosec B310 - validated
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise WinGuiError(
                f"Erro remoto HTTP {exc.code} em POST {path}: {body}",
                details={"remote_url": self.remote_url, "status": exc.code},
            ) from exc

    def _mirror_shot(self, res: dict[str, Any], label: str) -> dict[str, Any]:
        """Cache a local PNG mirror of the remote live frame so MCP can embed the image cleanly."""
        try:
            jpg = self.live_frame(max_w=1280, som=False)
            if jpg:
                shot = self.out_dir / f"remote_{label}.jpg"
                shot.write_bytes(jpg)
                res["remote_preview_jpg"] = str(shot)
                if not res.get("screenshot") or not pathlib.Path(str(res["screenshot"])).is_file():
                    res["screenshot"] = str(shot)
        except Exception:  # noqa: BLE001
            pass
        return res

    # ---- Controller API parity ----
    def health(self) -> dict[str, Any]:
        data = self._get_json("/health")
        data["remote_url"] = self.remote_url
        data["remote_session"] = self.remote_session
        if self.sandbox_provider is not None:
            data["sandbox"] = "windows_sandbox"
        return data

    def events_snapshot(self) -> dict[str, Any]:
        data = self._get_json("/events")
        if isinstance(data.get("health"), dict):
            data["health"]["remote_url"] = self.remote_url
        return data

    def live_frame(self, max_w: int = 1080, som: bool = False) -> bytes:
        qs = urllib.parse.urlencode({"session": self.remote_session, "max_w": int(max_w), "som": 1 if som else 0})
        url = f"{self.remote_url}/live.jpg?{qs}"
        req = urllib.request.Request(url, headers=self._headers(is_json=False), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=6.0) as resp:  # nosec B310 - scheme validated in __init__
                return resp.read()
        except Exception:  # noqa: BLE001
            return capture_placeholder_frame(f"WinGuiAgent Remoto ({self.remote_url}) indisponivel...")

    def start(self, payload: dict[str, Any]) -> dict[str, Any]:
        fwd = dict(payload)
        if self.sandbox_provider is not None:
            # Inside Windows Sandbox we run natively on the Sandbox desktop without nested windows_sandbox
            fwd["sandbox"] = "none"
            fwd["isolated_desktop"] = False
            fwd["no_steal"] = False
            if self.sandbox_provider.sandbox_exe_path:
                fwd["exe_path"] = self.sandbox_provider.sandbox_exe_path
        res = self._post_json("/start", fwd)
        res["remote_url"] = self.remote_url
        if self.sandbox_provider is not None:
            res["windows_sandbox"] = {
                "wsb_path": str(self.sandbox_provider.wsb_path),
                "remote_url": self.remote_url,
                "viewer_url": self.sandbox_provider.viewer_url,
            }
        return self._mirror_shot(res, "start")

    def attach(self, payload: dict[str, Any]) -> dict[str, Any]:
        res = self._post_json("/attach", payload)
        res["remote_url"] = self.remote_url
        return self._mirror_shot(res, "attach")

    def list_windows(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._post_json("/windows", payload or {})

    def inspect(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._mirror_shot(self._post_json("/inspect", payload or {}), "inspect")

    def screenshot(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._mirror_shot(self._post_json("/screenshot", payload or {}), "screenshot")

    def crop(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/crop", payload)

    def click(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._mirror_shot(self._post_json("/click", payload), "click")

    def hover(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/hover", payload)

    def drag(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._mirror_shot(self._post_json("/drag", payload), "drag")

    def scroll(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._mirror_shot(self._post_json("/scroll", payload), "scroll")

    def type_text(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._mirror_shot(self._post_json("/type", payload), "type")

    def key(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._mirror_shot(self._post_json("/key", payload), "key")

    def menu(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._mirror_shot(self._post_json("/menu", payload), "menu")

    def window(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._mirror_shot(self._post_json("/window", payload), "window")

    def select_option(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._mirror_shot(self._post_json("/select", payload), "select")

    def set_checkbox(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._mirror_shot(self._post_json("/checkbox", payload), "checkbox")

    def read_table(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/table", payload)

    def file_dialog(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/file-dialog", payload)

    def clipboard(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/clipboard", payload)

    def ocr(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/ocr", payload)

    def find_image(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/find-image", payload)

    def diff(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/diff", payload)

    def lint(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._post_json("/lint", payload or {})

    def responsive_audit(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._post_json("/responsive-audit", payload or {})

    def a11y_audit(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._post_json("/a11y-audit", payload or {})

    def perf_summary(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._post_json("/perf", payload or {})

    def approve_baseline(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/approve-baseline", payload)

    def wait(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/wait", payload)

    def assert_state(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/assert", payload)

    def query(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/query", payload)

    def export_scenario(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post_json("/export-scenario", payload)

    def batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._mirror_shot(self._post_json("/batch", payload), "batch")

    def crash_check(self) -> dict[str, Any]:
        return self._post_json("/crash", {})

    def madexcept(self) -> dict[str, Any]:
        return self._post_json("/madexcept", {})

    def stop(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {"remote_url": self.remote_url}
        try:
            out.update(self._post_json("/stop", payload or {}))
        except Exception as exc:  # noqa: BLE001
            out["remote_stop_error"] = str(exc)
        if self.sandbox_provider is not None:
            out["windows_sandbox_cleanup"] = self.sandbox_provider.cleanup()
            self.sandbox_provider = None
        return out

    def close(self, kill_attached: bool = False) -> dict[str, Any]:
        if self._closed:
            return {"already_closed": True}
        self._closed = True
        return self.stop({"kill_attached": kill_attached})
