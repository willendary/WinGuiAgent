# -*- coding: utf-8 -*-
"""Lightweight non-focus-stealing Picture-in-Picture (PiP) live monitor for WinGuiAgent.

Displays a real-time floating preview of an application running inside an Isolated Desktop,
background window, or remote Windows Sandbox without stealing keyboard focus (WS_EX_NOACTIVATE).
When 'Controlar' is enabled, temporarily allows focus and forwards full mouse + keyboard input
(typing, Backspace, Delete, Enter, Tab, arrows, Ctrl+A/C/V/X/Z, right-click, double-click, scroll)
in strict FIFO order without logging keystrokes.
"""
from __future__ import annotations

import argparse
import ctypes
import io
import json
import os
import queue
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

_TK_MODIFIER_ONLY = {
    "Shift_L",
    "Shift_R",
    "Control_L",
    "Control_R",
    "Alt_L",
    "Alt_R",
    "Meta_L",
    "Meta_R",
    "Super_L",
    "Super_R",
    "Win_L",
    "Win_R",
    "Caps_Lock",
    "Num_Lock",
    "Scroll_Lock",
    "ISO_Level3_Shift",
}

_TK_SPECIAL_KEYS: dict[str, str] = {
    "BackSpace": "BACK",
    "Delete": "DELETE",
    "Return": "ENTER",
    "KP_Enter": "ENTER",
    "Tab": "TAB",
    "ISO_Left_Tab": "SHIFT+TAB",
    "Escape": "ESC",
    "Left": "LEFT",
    "Right": "RIGHT",
    "Up": "UP",
    "Down": "DOWN",
    "Home": "HOME",
    "End": "END",
    "Prior": "PGUP",
    "Next": "PGDN",
    "Insert": "INSERT",
    "space": "SPACE",
    "F1": "F1",
    "F2": "F2",
    "F3": "F3",
    "F4": "F4",
    "F5": "F5",
    "F6": "F6",
    "F7": "F7",
    "F8": "F8",
    "F9": "F9",
    "F10": "F10",
    "F11": "F11",
    "F12": "F12",
}


def set_no_activate_style(hwnd: int, enabled: bool = True) -> bool:
    """Toggle WS_EX_NOACTIVATE on a Win32 HWND (True = never steals focus; False = interactive keyboard control)."""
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
        new_style = (style | WS_EX_NOACTIVATE) if enabled else (style & ~WS_EX_NOACTIVATE)
        set_wl(int(hwnd), GWL_EXSTYLE, new_style)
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


def apply_no_activate_style(hwnd: int) -> bool:
    """Apply WS_EX_NOACTIVATE to a Win32 HWND so the floating PiP never steals focus when clicked/shown."""
    return set_no_activate_style(hwnd, enabled=True)


def map_tk_key_event(keysym: str, char: str, state: int = 0) -> tuple[str, str] | None:
    """Translate a Tkinter <KeyPress> event into ('key', '<CHORD>') or ('char', '<ch>') or None."""
    ks = (keysym or "").strip()
    if not ks or ks in _TK_MODIFIER_ONLY:
        return None

    ctrl = bool(state & 0x0004)
    shift = bool(state & 0x0001)
    alt = bool(state & 0x20000) or bool(state & 0x0008)

    # Ctrl+<key> / Alt+<key> shortcuts (e.g. CTRL+A, CTRL+C, CTRL+V, CTRL+Z, ALT+F4)
    if ctrl and not alt:
        if ks in _TK_SPECIAL_KEYS:
            base = _TK_SPECIAL_KEYS[ks]
            return ("key", f"CTRL+{base}" if "CTRL+" not in base else base)
        if len(ks) == 1 and ks.isalnum():
            mods = ["CTRL"]
            if shift:
                mods.append("SHIFT")
            return ("key", "+".join([*mods, ks.upper()]))
        # Windows Tk sends control code \x01..\x1a for Ctrl+A..Z even on non-ASCII layouts
        if char and len(char) == 1 and 1 <= ord(char) <= 26:
            letter = chr(ord("A") + ord(char) - 1)
            return ("key", f"CTRL+SHIFT+{letter}" if shift else f"CTRL+{letter}")
        return None

    if alt and not ctrl:
        if ks in _TK_SPECIAL_KEYS:
            return ("key", f"ALT+{_TK_SPECIAL_KEYS[ks]}")
        if len(ks) == 1 and ks.isalnum():
            return ("key", f"ALT+{ks.upper()}")

    # Navigation, editing & function keys (BackSpace, Delete, Enter, Tab, Arrows, Home/End, F1..F12)
    if ks in _TK_SPECIAL_KEYS:
        mapped = _TK_SPECIAL_KEYS[ks]
        if mapped == "SPACE" and not shift and not alt:
            return ("char", " ")
        if shift and mapped in ("TAB", "LEFT", "RIGHT", "UP", "DOWN", "HOME", "END"):
            return ("key", f"SHIFT+{mapped}")
        return ("key", mapped)

    # Normal printable character (letters, digits, symbols, accents like ç, ã, é, @, &)
    if char and len(char) == 1 and ord(char) >= 32 and ord(char) != 127:
        return ("char", char)

    return None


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
    root.minsize(340, 230)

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
        "active_hwnd": None,
        "outer_hwnd": 0,
    }
    lock = threading.Lock()
    input_queue: queue.Queue[tuple[str, dict[str, Any]] | None] = queue.Queue()
    refresh_now = threading.Event()

    # Dedicated serialized FIFO input worker so fast typing & Backspace always preserve exact order!
    def _input_sender() -> None:
        while not state["stopping"]:
            item = input_queue.get()
            if item is None:
                break
            path, body = item
            try:
                if path in ("/type", "/key") and state.get("active_hwnd") and "child_hwnd" not in body:
                    body["child_hwnd"] = state["active_hwnd"]
                resp = _http_post_json(f"{base}{path}", {"session": session, **body}, token=eff_token, timeout=5.0)
                if path == "/click":
                    det = resp.get("detail") if isinstance(resp, dict) else None
                    if isinstance(det, dict) and det.get("target_hwnd"):
                        state["active_hwnd"] = int(det["target_hwnd"])
                refresh_now.set()
            except Exception:  # noqa: BLE001
                pass

    sender_thread = threading.Thread(target=_input_sender, daemon=True, name="wga-pip-input")
    sender_thread.start()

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
        refresh_now.set()

    def toggle_remote() -> None:
        state["remote"] = not state["remote"]
        btn_remote.configure(
            text="Controlando" if state["remote"] else "Controlar",
            **_btn_style(active=state["remote"], warn=True),
        )
        if state["remote"]:
            if state["outer_hwnd"]:
                set_no_activate_style(state["outer_hwnd"], enabled=False)
            canvas.configure(cursor="crosshair", highlightthickness=2, highlightbackground="#f59e0b", highlightcolor="#f59e0b")
            root.title(f"WinGuiAgent PiP — {session} [CONTROLE ATIVO: mouse + teclado]")
            try:
                root.focus_force()
                canvas.focus_set()
            except Exception:  # noqa: BLE001
                pass
        else:
            if state["outer_hwnd"]:
                set_no_activate_style(state["outer_hwnd"], enabled=True)
            canvas.configure(cursor="arrow", highlightthickness=0)
            root.title(f"WinGuiAgent PiP — {session}")

    def toggle_pause() -> None:
        state["paused"] = not state["paused"]
        btn_pause.configure(text="Retomar" if state["paused"] else "Pausar", **_btn_style(active=state["paused"]))

    def toggle_top() -> None:
        state["topmost"] = not state["topmost"]
        root.attributes("-topmost", state["topmost"])
        btn_top.configure(**_btn_style(active=state["topmost"]))

    def open_web() -> None:
        webbrowser.open(urls["url"])

    btn_opts = {"relief": tk.FLAT, "font": ("Segoe UI", 8), "padx": 6, "pady": 2, "bd": 0, "takefocus": 0}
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

    canvas = tk.Canvas(root, bg="#020617", highlightthickness=0, takefocus=1)
    canvas.pack(fill=tk.BOTH, expand=True)
    tk_photo_ref: list[Any] = [None]

    def _canvas_to_app_xy(ex: int, ey: int) -> tuple[int, int] | None:
        ox, oy, rw, rh = state["render_box"]
        nw, nh = state["natural_size"]
        if rw <= 0 or rh <= 0 or nw <= 0 or nh <= 0:
            return None
        if not (ox <= ex <= ox + rw and oy <= ey <= oy + rh):
            return None
        rx = int(round(((ex - ox) / rw) * nw))
        ry = int(round(((ey - oy) / rh) * nh))
        return rx, ry

    def on_left_click(event: Any) -> None:
        if not state["remote"]:
            return
        canvas.focus_set()
        pt = _canvas_to_app_xy(event.x, event.y)
        if pt is None:
            return
        input_queue.put(("/click", {"x": pt[0], "y": pt[1], "capture": False, "wait_after": 0.05, "self_heal": False}))

    def on_double_click(event: Any) -> None:
        if not state["remote"]:
            return
        canvas.focus_set()
        pt = _canvas_to_app_xy(event.x, event.y)
        if pt is None:
            return
        input_queue.put(("/click", {"x": pt[0], "y": pt[1], "double": True, "capture": False, "wait_after": 0.05, "self_heal": False}))

    def on_right_click(event: Any) -> None:
        if not state["remote"]:
            return
        canvas.focus_set()
        pt = _canvas_to_app_xy(event.x, event.y)
        if pt is None:
            return
        input_queue.put(("/click", {"x": pt[0], "y": pt[1], "right": True, "capture": False, "wait_after": 0.05, "self_heal": False}))

    def on_wheel(event: Any) -> None:
        if not state["remote"]:
            return
        pt = _canvas_to_app_xy(event.x, event.y)
        delta = int(round(event.delta / 120.0)) or (1 if event.delta > 0 else -1)
        body: dict[str, Any] = {"delta": delta, "capture": False, "wait_after": 0.05}
        if pt is not None:
            body["x"], body["y"] = pt[0], pt[1]
        input_queue.put(("/scroll", body))

    def on_key_press(event: Any) -> str | None:
        if not state["remote"]:
            return None
        mapped = map_tk_key_event(event.keysym, event.char, int(event.state or 0))
        if mapped is None:
            return None
        kind, val = mapped
        if kind == "char":
            input_queue.put(
                (
                    "/type",
                    {
                        "text": val,
                        "clear": False,
                        "mode": "char",
                        "click_first": False,
                        "use_last_target": True,
                        "secret": True,
                        "silent": True,
                        "capture": False,
                        "wait_after": 0.0,
                    },
                )
            )
        else:
            input_queue.put(
                (
                    "/key",
                    {
                        "key": val,
                        "use_last_target": True,
                        "silent": True,
                        "capture": False,
                        "wait_after": 0.0,
                    },
                )
            )
        # Prevent Tab / Alt from moving Tkinter's own focus off the canvas
        return "break"

    canvas.bind("<Button-1>", on_left_click)
    canvas.bind("<Double-Button-1>", on_double_click)
    canvas.bind("<Button-3>", on_right_click)
    canvas.bind("<MouseWheel>", on_wheel)
    root.bind("<KeyPress>", on_key_press)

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
                        ctrl_tag = " · CONTROLE" if state["remote"] else ""
                        txt = f"{mode_tag} · PID {pid}{ctrl_tag}" if pid else f"{mode_tag} · AGUARDANDO{ctrl_tag}"
                        with lock:
                            state["status_text"] = txt
                    except Exception:  # noqa: BLE001
                        pass

            rem = interval_s - (time.monotonic() - t0)
            if rem > 0:
                refresh_now.wait(timeout=min(rem, 0.25))
                refresh_now.clear()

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
        root.after(max(50, int(interval_s * 1000)), _ui_tick)

    def _on_close() -> None:
        state["stopping"] = True
        refresh_now.set()
        input_queue.put(None)
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", _on_close)
    root.update_idletasks()
    try:
        hwnd = int(ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id())
        state["outer_hwnd"] = hwnd
        apply_no_activate_style(hwnd)
    except Exception:  # noqa: BLE001
        pass

    root.after(100, _ui_tick)
    root.mainloop()
    state["stopping"] = True
    refresh_now.set()
    input_queue.put(None)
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
