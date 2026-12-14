# -*- coding: utf-8 -*-
"""Lightweight non-focus-stealing Picture-in-Picture (PiP) live monitor for WinGuiAgent.

Displays a real-time floating preview of an application running inside an Isolated Desktop,
background window, or remote Windows Sandbox without stealing keyboard focus (WS_EX_NOACTIVATE).
"""
from __future__ import annotations

import argparse
import ctypes
import io
import json
import os
import subprocess
import sys
import threading
import time
from typing import Any
import urllib.parse
import urllib.request
import webbrowser

from PIL import Image

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020


def apply_no_activate_style(hwnd: int) -> bool:
    """Apply WS_EX_NOACTIVATE to a Win32 HWND so the floating PiP never steals focus when clicked/shown."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
        get_wl = u32.GetWindowLongPtrW if is_64 else u32.GetWindowLongW
        set_wl = u32.SetWindowLongPtrW if is_64 else u32.SetWindowLongW
        get_wl.argtypes = [ctypes.c_void_p, ctypes.c_int]
        get_wl.restype = ctypes.c_ssize_t
        set_wl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        set_wl.restype = ctypes.c_ssize_t
        style = int(get_wl(int(hwnd), GWL_EXSTYLE))
        set_wl(int(hwnd), GWL_EXSTYLE, style | WS_EX_NOACTIVATE)
        u32.SetWindowPos(
            int(hwnd),
            0,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
        return True
    except Exception:  # noqa: BLE001
        return False


def build_viewer_urls(
    base_url: str,
    *,
    session: str = "default",
    token: str = "",
    fps: float = 4.0,
) -> dict[str, str]:
    """Build canonical viewer, compact PiP, snapshot, and MJPEG stream URLs for a daemon."""
    base = base_url.rstrip("/")
    sess_q = urllib.parse.quote(session or "default", safe="")
    tok_q = f"&token={urllib.parse.quote(token, safe='')}" if token else ""
    fps_val = max(0.5, min(15.0, float(fps)))
    return {
        "base_url": base,
        "url": f"{base}/viewer?session={sess_q}&stream=1&fps={fps_val:g}{tok_q}",
        "compact_url": f"{base}/viewer?session={sess_q}&compact=1&stream=1&fps={fps_val:g}{tok_q}",
        "stream_url": f"{base}/stream.mjpeg?session={sess_q}&fps={fps_val:g}{tok_q}",
        "snapshot_url": f"{base}/live.jpg?session={sess_q}{tok_q}",
    }


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"URL HTTP/HTTPS invalida para preview: {url!r}")
    return url


def open_live_preview(
    mode: str,
    base_url: str,
    *,
    session: str = "default",
    token: str = "",
    fps: float = 4.0,
    width: int = 520,
    height: int = 360,
    topmost: bool = True,
) -> dict[str, Any]:
    """Open live preview in 'pip' (floating non-stealing window), 'browser', or 'none' (URL only)."""
    urls = build_viewer_urls(base_url, session=session, token=token, fps=fps)
    eff_mode = (mode or "none").strip().lower()
    if eff_mode == "browser":
        webbrowser.open(urls["url"])
        return {"mode": "browser", "opened": True, "pip_pid": None, **urls}

    if eff_mode == "pip":
        cmd = [
            sys.executable,
            "-m",
            "win_gui_agent.live_pip",
            "--url",
            urls["base_url"],
            "--session",
            session,
            "--fps",
            str(fps),
            "--width",
            str(width),
            "--height",
            str(height),
        ]
        if not topmost:
            cmd.append("--no-topmost")
        env = os.environ.copy()
        if token:
            env["WINGUI_AUTH_TOKEN"] = token
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(cmd, env=env, creationflags=creation_flags)
        return {"mode": "pip", "opened": True, "pip_pid": int(proc.pid), **urls}

    return {"mode": "none", "opened": False, "pip_pid": None, **urls}


def _http_get_bytes(url: str, token: str = "", timeout: float = 3.0) -> bytes:
    _validate_http_url(url)
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - scheme validated above
        return resp.read()


def _http_post_json(url: str, payload: dict[str, Any], token: str = "", timeout: float = 5.0) -> dict[str, Any]:
    _validate_http_url(url)
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - scheme validated above
        return json.loads(resp.read().decode("utf-8"))


def run_pip_window(
    base_url: str,
    *,
    session: str = "default",
    token: str = "",
    fps: float = 4.0,
    width: int = 520,
    height: int = 360,
    topmost: bool = True,
) -> int:
    """Launch the interactive Tkinter/PIL Picture-in-Picture window on the user's desktop."""
    import tkinter as tk
    from PIL import ImageTk

    base = _validate_http_url(base_url).rstrip("/")
    eff_token = (token or os.environ.get("WINGUI_AUTH_TOKEN", "")).strip()
    urls = build_viewer_urls(base, session=session, token=eff_token, fps=fps)
    interval_s = 1.0 / max(0.5, min(15.0, float(fps)))

    root = tk.Tk()
    root.title(f"WinGuiAgent PiP — {session}")
    root.configure(bg="#0b1120")
    root.attributes("-topmost", bool(topmost))

    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    pos_x = max(16, sw - width - 24)
    pos_y = max(16, sh - height - 64)
    root.geometry(f"{width}x{height}+{pos_x}+{pos_y}")
    root.minsize(320, 220)

    state: dict[str, Any] = {
        "paused": False,
        "som": False,
        "remote": False,
        "topmost": bool(topmost),
        "stopping": False,
        "latest_img": None,
        "status_text": "CONECTANDO...",
        "natural_size": (1, 1),
        "render_box": (0, 0, 1, 1),
    }
    lock = threading.Lock()

    # Compact dark toolbar
    bar = tk.Frame(root, bg="#111827", height=30)
    bar.pack(fill=tk.X, side=tk.TOP)

    status_lbl = tk.Label(
        bar,
        text="CONECTANDO",
        bg="#1e293b",
        fg="#38bdf8",
        font=("Segoe UI", 8, "bold"),
        padx=7,
        pady=2,
    )
    status_lbl.pack(side=tk.LEFT, padx=(6, 4), pady=4)

    def _btn_style(active: bool = False, warn: bool = False) -> dict[str, Any]:
        if warn and active:
            return {"bg": "#92400e", "fg": "#fef3c7"}
        if active:
            return {"bg": "#0284c7", "fg": "#ffffff"}
        return {"bg": "#1e293b", "fg": "#e2e8f0"}

    def toggle_som() -> None:
        state["som"] = not state["som"]
        btn_som.configure(**_btn_style(active=state["som"]))

    def toggle_remote() -> None:
        state["remote"] = not state["remote"]
        btn_remote.configure(**_btn_style(active=state["remote"], warn=True))
        canvas.configure(cursor="crosshair" if state["remote"] else "arrow")

    def toggle_pause() -> None:
        state["paused"] = not state["paused"]
        btn_pause.configure(text="Retomar" if state["paused"] else "Pausar", **_btn_style(active=state["paused"]))

    def toggle_top() -> None:
        state["topmost"] = not state["topmost"]
        root.attributes("-topmost", state["topmost"])
        btn_top.configure(**_btn_style(active=state["topmost"]))

    def open_web() -> None:
        webbrowser.open(urls["url"])

    btn_opts = {"relief": tk.FLAT, "font": ("Segoe UI", 8), "padx": 6, "pady": 2, "bd": 0}
    btn_web = tk.Button(bar, text="Web", command=open_web, **_btn_style(), **btn_opts)
    btn_web.pack(side=tk.RIGHT, padx=(2, 6), pady=4)
    btn_pause = tk.Button(bar, text="Pausar", command=toggle_pause, **_btn_style(), **btn_opts)
    btn_pause.pack(side=tk.RIGHT, padx=2, pady=4)
    btn_top = tk.Button(bar, text="Fixar", command=toggle_top, **_btn_style(active=topmost), **btn_opts)
    btn_top.pack(side=tk.RIGHT, padx=2, pady=4)
    btn_som = tk.Button(bar, text="SoM", command=toggle_som, **_btn_style(), **btn_opts)
    btn_som.pack(side=tk.RIGHT, padx=2, pady=4)
    btn_remote = tk.Button(bar, text="Controlar", command=toggle_remote, **_btn_style(), **btn_opts)
    btn_remote.pack(side=tk.RIGHT, padx=2, pady=4)

    canvas = tk.Canvas(root, bg="#020617", highlightthickness=0)
    canvas.pack(fill=tk.BOTH, expand=True)
    tk_photo_ref: list[Any] = [None]

    def on_canvas_click(event: Any) -> None:
        if not state["remote"]:
            return
        ox, oy, rw, rh = state["render_box"]
        nw, nh = state["natural_size"]
        if rw <= 0 or rh <= 0 or nw <= 0 or nh <= 0:
            return
        if not (ox <= event.x <= ox + rw and oy <= event.y <= oy + rh):
            return
        rx = int(round(((event.x - ox) / rw) * nw))
        ry = int(round(((event.y - oy) / rh) * nh))

        def _send_click() -> None:
            try:
                _http_post_json(
                    f"{base}/click",
                    {"session": session, "x": rx, "y": ry, "capture": False, "wait_after": 0.2},
                    token=eff_token,
                )
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_send_click, daemon=True).start()

    canvas.bind("<Button-1>", on_canvas_click)

    def _fetcher() -> None:
        sess_q = urllib.parse.quote(session, safe="")
        last_health_t = 0.0
        while not state["stopping"]:
            t0 = time.monotonic()
            if not state["paused"]:
                try:
                    som_flag = 1 if state["som"] else 0
                    raw = _http_get_bytes(
                        f"{base}/live.jpg?session={sess_q}&max_w=1080&som={som_flag}",
                        token=eff_token,
                        timeout=3.0,
                    )
                    pil_img = Image.open(io.BytesIO(raw)).convert("RGB")
                    with lock:
                        state["latest_img"] = pil_img
                except Exception:  # noqa: BLE001
                    with lock:
                        state["status_text"] = "OFFLINE"

                now = time.monotonic()
                if now - last_health_t >= 1.5:
                    last_health_t = now
                    try:
                        h_raw = _http_get_bytes(f"{base}/health?session={sess_q}", token=eff_token, timeout=2.0)
                        h = json.loads(h_raw.decode("utf-8"))
                        pid = h.get("active_pid")
                        mode_tag = (
                            "SANDBOX"
                            if h.get("remote_url")
                            else ("VIRTUAL" if h.get("isolated_desktop") else "BG")
                        )
                        txt = f"{mode_tag} · PID {pid}" if pid else f"{mode_tag} · AGUARDANDO"
                        with lock:
                            state["status_text"] = txt
                    except Exception:  # noqa: BLE001
                        pass

            rem = interval_s - (time.monotonic() - t0)
            if rem > 0:
                time.sleep(min(rem, 0.25))

    worker = threading.Thread(target=_fetcher, daemon=True, name="wga-pip-fetcher")
    worker.start()

    def _ui_tick() -> None:
        if state["stopping"]:
            return
        with lock:
            pil_img = state["latest_img"]
            st_txt = state["status_text"]
        status_lbl.configure(text=st_txt)
        if pil_img is not None:
            cw = max(64, canvas.winfo_width())
            ch = max(64, canvas.winfo_height())
            iw, ih = pil_img.size
            scale = min(cw / max(1, iw), ch / max(1, ih))
            rw = max(1, int(iw * scale))
            rh = max(1, int(ih * scale))
            ox = (cw - rw) // 2
            oy = (ch - rh) // 2
            resized = pil_img.resize((rw, rh), Image.Resampling.BILINEAR)
            photo = ImageTk.PhotoImage(resized)
            tk_photo_ref[0] = photo
            state["natural_size"] = (iw, ih)
            state["render_box"] = (ox, oy, rw, rh)
            canvas.delete("all")
            canvas.create_image(ox, oy, anchor=tk.NW, image=photo)
        root.after(max(60, int(interval_s * 1000)), _ui_tick)

    def _on_close() -> None:
        state["stopping"] = True
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", _on_close)
    root.update_idletasks()
    try:
        # Apply WS_EX_NOACTIVATE to the outer Win32 frame HWND so it never steals focus
        hwnd = int(ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id())
        apply_no_activate_style(hwnd)
    except Exception:  # noqa: BLE001
        pass

    root.after(120, _ui_tick)
    root.mainloop()
    state["stopping"] = True
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wga-pip", description="WinGuiAgent Picture-in-Picture Live Monitor")
    parser.add_argument("--url", default="http://127.0.0.1:18765", help="Base URL of WinGuiAgent HTTP daemon")
    parser.add_argument("--session", default="default", help="Session ID to watch")
    parser.add_argument("--token", default="", help="Bearer auth token (or WINGUI_AUTH_TOKEN env)")
    parser.add_argument("--fps", type=float, default=4.0, help="Refresh rate (0.5 - 15 FPS)")
    parser.add_argument("--width", type=int, default=520, help="Initial window width")
    parser.add_argument("--height", type=int, default=360, help="Initial window height")
    parser.add_argument("--no-topmost", action="store_true", help="Do not keep window always on top")
    args = parser.parse_args(argv)
    return run_pip_window(
        args.url,
        session=args.session,
        token=args.token,
        fps=args.fps,
        width=args.width,
        height=args.height,
        topmost=not args.no_topmost,
    )


if __name__ == "__main__":
    raise SystemExit(main())
