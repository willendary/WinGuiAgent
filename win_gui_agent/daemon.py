# -*- coding: utf-8 -*-
"""Persistent localhost HTTP daemon and session controller for WinGuiAgent."""
from __future__ import annotations

from concurrent.futures import Future
import hashlib
import os
import pathlib
import queue
import re
import shutil
import subprocess
import threading
import time
from typing import Any, Callable

import uiautomation as auto

from win_gui_agent.assertions import evaluate_assertion
from win_gui_agent.audits import run_a11y_audit, run_responsive_audit
from win_gui_agent.config import AppProfile, WinGuiSettings
from win_gui_agent.crash import decode_exit_code, detect_crashes_in_windows, inspect_crashes, inspect_madexcept
from win_gui_agent.desktop import IsolatedDesktop, WindowsJobObject, get_current_desktop_name
from win_gui_agent.diagnostics import PerfTracker, check_uipi_mismatch
from win_gui_agent.errors import (
    InvalidArgumentError,
    ProcessNotRunningError,
    SessionLimitError,
    SessionNotFoundError,
)
from win_gui_agent.security import SecurityPolicy, redact_command, redact_password_regions
from win_gui_agent.grounding import (
    click_grounded_self_healing,
    collect_elements,
    enrich_elements_with_ocr,
    resolve_element,
    type_into_grounded_element,
)
from win_gui_agent.linter import lint_window_layout
from win_gui_agent.logging_config import get_logger
from win_gui_agent.recorder import export_recorded_scenario
from win_gui_agent.sandboxes import NoneSandbox, SandboxProvider, create_sandbox, prune_orphans
from win_gui_agent.semantic import (
    clipboard_get,
    clipboard_set,
    handle_file_dialog,
    read_table as semantic_read_table,
    select_option as semantic_select_option,
    set_checkbox as semantic_set_checkbox,
)
from win_gui_agent.video import SessionVideoRecorder
from win_gui_agent.viewer import generate_replay_html
from win_gui_agent.vision import (
    compare_images,
    compute_frame_diff_ratio,
    compute_state_delta,
    crop_window_region,
    detect_dynamic_rects,
    find_template_in_image,
    find_text_in_ocr,
    format_compact_elements,
    render_annotated_image,
    run_windows_ocr,
)
from win_gui_agent.win32_backend import (
    SW_SHOWNOACTIVATE,
    capture_composite_frame,
    capture_placeholder_frame,
    capture_window_image,
    capture_window_png,
    click_at_screen,
    drag_between_screen,
    enum_all_windows,
    find_pids_by_name,
    get_process_tree_pids,
    get_visual_rect,
    hover_at_screen,
    invoke_menu_item,
    is_pid_alive,
    list_menu_items,
    manage_window,
    norm_label,
    scroll_at_screen,
    select_window,
    send_key,
    terminate_process_tree,
    type_into,
    u32,
)


def _safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "_", text).strip("_")[:32] or "window"


_log = get_logger("daemon")
_WORKER_STOP = object()


class _UiWorkerThread(threading.Thread):
    """Single COM-initialized STA thread for all Win32 / UIAutomation calls with deterministic shutdown."""

    def __init__(self, name: str = "WinGuiWorker") -> None:
        super().__init__(daemon=True, name=name)
        self._tasks: queue.Queue[Any] = queue.Queue()
        self._closed = False
        self._close_lock = threading.Lock()
        self._active_tasks = 0
        self.start()

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def is_busy(self) -> bool:
        return self._active_tasks > 0 or not self._tasks.empty()

    def submit(self, fn: Callable[[], Any]) -> Any:
        with self._close_lock:
            if self._closed or not self.is_alive():
                raise RuntimeError("Worker STA da sessao ja foi encerrado.")
            self._active_tasks += 1
            fut: Future = Future()
            self._tasks.put((fn, fut))
        return fut.result(timeout=200)

    def close(self, timeout: float = 5.0) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            self._tasks.put(_WORKER_STOP)
        if threading.current_thread() is not self and self.is_alive():
            self.join(timeout=timeout)

    def run(self) -> None:
        with auto.UIAutomationInitializerInThread():
            while True:
                item = self._tasks.get()
                if item is _WORKER_STOP:
                    break
                fn, fut = item
                try:
                    fut.set_result(fn())
                except BaseException as exc:  # noqa: BLE001
                    fut.set_exception(exc)
                finally:
                    with self._close_lock:
                        self._active_tasks = max(0, self._active_tasks - 1)


class GuiSessionController:
    """Owns the current target process (launched or attached), sandbox, element cache, and visual artifacts."""

    def __init__(self, out_dir: str | pathlib.Path, policy: SecurityPolicy | None = None) -> None:
        self.out_dir = pathlib.Path(out_dir).resolve()
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.policy: SecurityPolicy = policy or SecurityPolicy()
        self.worker = _UiWorkerThread()
        self.sandbox: SandboxProvider | None = None
        self.isolated_desktop: IsolatedDesktop | None = None
        self.job_object: WindowsJobObject | None = None
        self.video_recorder: SessionVideoRecorder | None = None
        self.perf = PerfTracker()
        self.uipi_info: dict[str, Any] = {}
        self.proc: subprocess.Popen | None = None
        self.root_pid: int | None = None
        self.attached: bool = False
        self.profile: AppProfile = AppProfile()
        self.no_steal: bool = bool(WinGuiSettings.load().no_steal)
        self._shot_seq = 0
        self.events: list[dict[str, Any]] = []
        self.recorded_steps: list[dict[str, Any]] = []
        self._elements_cache: dict[int, list[dict[str, Any]]] = {}
        self._prev_elements_cache: dict[int, list[dict[str, Any]]] = {}
        self.last_click: dict[str, Any] | None = None
        self.last_target_hwnd: int | None = None
        self.last_crash_detected = False
        self.last_mad_except = False
        self._frame_lock = threading.Lock()
        self._last_frame_ts = 0.0
        self._last_frame_key = ""
        self._last_frame_bytes = b""
        self._closed = False

    def _record_event(
        self,
        action: str,
        summary: str,
        window_cls: str = "",
        snap: dict[str, Any] | None = None,
        passed: bool | None = None,
        screenshot: str | None = None,
        annotated: str | None = None,
        diff_png: str | None = None,
    ) -> None:
        shot_path = screenshot
        ann_path = annotated
        if snap and snap.get("windows"):
            w0 = snap["windows"][0]
            if not shot_path:
                shot_path = w0.get("screenshot")
            if not ann_path:
                ann_path = w0.get("annotated_screenshot")
            if not window_cls:
                window_cls = w0.get("cls", "")
            self.last_mad_except = bool(snap.get("mad_except_detected", False))
            self.last_crash_detected = bool(snap.get("crash_detected", False))
        self.events.append(
            {
                "time": time.strftime("%H:%M:%S"),
                "action": action,
                "window_cls": window_cls,
                "summary": summary,
                "passed": passed,
                "screenshot": shot_path,
                "screenshot_name": pathlib.Path(shot_path).name if shot_path else None,
                "annotated": ann_path,
                "annotated_name": pathlib.Path(ann_path).name if ann_path else None,
                "diff_png": diff_png,
                "diff_name": pathlib.Path(diff_png).name if diff_png else None,
            }
        )
        if len(self.events) > 600:
            self.events = self.events[-600:]
        _log.info(
            "session_event",
            extra={"action": action, "data": {"summary": summary, "window_cls": window_cls, "passed": passed}},
        )

    def _next_shot_path(self, cls_name: str, suffix: str = "") -> pathlib.Path:
        self._shot_seq += 1
        tag = f"_{suffix}" if suffix else ""
        return self.out_dir / f"{self._shot_seq:03d}_{_safe_name(cls_name)}{tag}.png"

    def _is_target_alive(self) -> bool:
        if self.proc is not None:
            if self.proc.poll() is None:
                return True
            # Launcher may have spawned child processes that are still running
            if self.root_pid:
                tree = get_process_tree_pids(self.root_pid) - {self.root_pid}
                return any(is_pid_alive(p) for p in tree)
            return False
        if self.root_pid is not None:
            return is_pid_alive(self.root_pid)
        return False

    def _active_pids(self) -> set[int]:
        if self.root_pid is None:
            return set()
        return get_process_tree_pids(self.root_pid)

    def _check_policy(self, action: str, payload: dict[str, Any] | None = None) -> None:
        sb_active = self.sandbox is not None and getattr(self.sandbox, "kind", "none") != "none"
        self.policy.check_action(action, payload, sandbox_active=sb_active, attached=self.attached)

    def _require_pids(self) -> set[int]:
        if self.root_pid is None:
            raise ProcessNotRunningError(
                "Nenhuma sessao ativa. Execute 'start' ou 'attach' primeiro.",
                hint="Inicie um executavel com start(exe_path=...) ou conecte-se via attach(...).",
            )
        if not self._is_target_alive():
            rc = self.proc.poll() if self.proc else None
            exit_info = decode_exit_code(rc)
            raise ProcessNotRunningError(
                f"Processo alvo (PID={self.root_pid}) nao esta mais em execucao (rc={rc}, {exit_info['name']}).",
                details={"pid": self.root_pid, "returncode": rc, "exit_info": exit_info},
            )
        return self._active_pids()

    def _select_target_window(self, payload: dict[str, Any]) -> dict[str, Any]:
        pids = self._require_pids()
        return select_window(
            pids,
            hwnd=payload.get("hwnd"),
            cls=payload.get("window_cls") or payload.get("cls"),
            title=payload.get("window_title") or payload.get("title"),
            ignore_classes=self.profile.ignore_window_classes,
        )

    def _get_or_collect_elements(self, hwnd: int, force_refresh: bool = False) -> list[dict[str, Any]]:
        if not force_refresh and hwnd in self._elements_cache:
            return self._elements_cache[hwnd]
        elements, _, _ = collect_elements(hwnd, max_depth=5, max_nodes=140)
        self._elements_cache[hwnd] = elements
        return elements

    def _auto_wait_timeout(self, payload: dict[str, Any]) -> float:
        if payload.get("timeout_s") is not None:
            return max(0.0, float(payload["timeout_s"]))
        return max(0.0, float(self.profile.auto_wait_s or 0.0))

    def _select_target_window_with_wait(self, payload: dict[str, Any]) -> tuple[dict[str, Any], float]:
        timeout_s = self._auto_wait_timeout(payload)
        t0 = time.time()
        while True:
            try:
                return self._select_target_window(payload), round(time.time() - t0, 3)
            except Exception as exc:  # noqa: BLE001
                if time.time() - t0 >= timeout_s:
                    raise exc
                time.sleep(0.2)

    def _resolve_window_and_element(
        self,
        payload: dict[str, Any],
        default_control_type: str | None = None,
        require_enabled: bool = True,
    ) -> tuple[dict[str, Any], dict[str, Any], str, float]:
        """Playwright-style Auto-Wait: poll until window & target element exist (and are enabled) within timeout_s."""
        timeout_s = self._auto_wait_timeout(payload)
        t0 = time.time()
        last_err: Exception | None = None
        attempt = 0

        while True:
            attempt += 1
            try:
                w = self._select_target_window(payload)
                use_cache = attempt == 1 and payload.get("ref") is not None and w["hwnd"] in self._elements_cache
                elements = self._get_or_collect_elements(w["hwnd"], force_refresh=not use_cache)
                el, how = resolve_element(
                    elements,
                    ref=payload.get("ref"),
                    name=payload.get("name"),
                    automation_id=payload.get("automation_id"),
                    control_type=payload.get("control_type") or default_control_type,
                    child_hwnd=payload.get("child_hwnd"),
                    child_idx=payload.get("child_idx"),
                )
                if require_enabled and el.get("enabled") is False:
                    raise RuntimeError(f"Controle {how} encontrado, mas esta desabilitado (enabled=False).")
                return w, el, how, round(time.time() - t0, 3)
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if time.time() - t0 >= timeout_s:
                    raise last_err
                time.sleep(0.2)

    def health(self) -> dict[str, Any]:
        active = self.root_pid if self._is_target_alive() else None
        srv_prof = getattr(self.sandbox, "server_profile_name", None)
        return {
            "ok": True,
            "active_pid": active,
            "mode": "attached" if self.attached else ("launched" if active else "idle"),
            "security_mode": str(self.policy.mode),
            "input_mode": self.profile.input_mode,
            "no_steal": self.no_steal,
            "isolated_desktop": self.isolated_desktop is not None,
            "auto_wait_s": self.profile.auto_wait_s,
            "sandbox": self.sandbox.kind if self.sandbox else "none",
            "desktop": self.isolated_desktop.full_name if self.isolated_desktop else get_current_desktop_name(),
            "uipi": self.uipi_info,
            "perf_latest": self.perf.samples[-1] if self.perf.samples else None,
            "recorded_steps": len(self.recorded_steps),
            "out_dir": str(self.out_dir),
            "server_profile": srv_prof,
            "tmp_dir": str(self.sandbox.tmp_dir) if (self.sandbox and self.sandbox.tmp_dir) else None,
        }

    def list_windows(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}

        def _do() -> dict[str, Any]:
            all_desktop = bool(payload.get("all", False)) or (self.root_pid is None)
            pids = None if all_desktop else self._active_pids()
            wins = enum_all_windows(pids=pids, include_minimized=bool(payload.get("include_minimized", False)))
            return {"scope": "desktop" if all_desktop else "session", "count": len(wins), "windows": wins}

        return self.worker.submit(_do)

    def start(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("start", payload)
        settings_now = WinGuiSettings.load()
        use_isolated = (
            bool(payload["isolated_desktop"])
            if "isolated_desktop" in payload
            else bool(settings_now.isolated_desktop)
        )

        # Clean prior state and recreate a fresh STA worker thread before binding a new IsolatedDesktop
        # (Win32 SetThreadDesktop fails on any thread that already created hidden COM/UIA windows).
        if self.root_pid is not None or self.sandbox is not None or self.isolated_desktop is not None:
            if not self.worker.closed and self.worker.is_alive():
                self.worker.submit(self._cleanup_sync)
        if use_isolated or self.worker.closed or not self.worker.is_alive():
            old_worker = self.worker
            self.worker = _UiWorkerThread()
            if not old_worker.closed:
                old_worker.close(timeout=3.0)

        def _launch() -> tuple[str, list[str], dict[str, Any] | None, dict[str, Any]]:
            profile_path = payload.get("profile")
            profile = AppProfile.from_json(profile_path) if profile_path else AppProfile()

            if payload.get("exe_path"):
                profile.exe_path = str(payload["exe_path"])
            if payload.get("cwd"):
                profile.cwd = str(payload["cwd"])
            if payload.get("input_mode"):
                profile.input_mode = str(payload["input_mode"])
            if "no_steal" in payload:
                profile.no_steal = bool(payload["no_steal"])
            else:
                profile.no_steal = bool(settings_now.no_steal if not profile_path else profile.no_steal)
            if payload.get("auto_wait_s") is not None:
                profile.auto_wait_s = float(payload["auto_wait_s"])
            if isinstance(payload.get("env"), dict):
                profile.env.update({str(k): str(v) for k, v in payload["env"].items()})

            if payload.get("sandbox"):
                profile.sandbox = str(payload["sandbox"])
            if payload.get("source_fdb"):
                profile.sandbox = "firebird_sky"
                profile.firebird_sky.source_fdb = str(payload["source_fdb"])
            if payload.get("sqlite_db"):
                profile.sandbox = "sqlite"
                profile.sqlite.source_db = str(payload["sqlite_db"])
            if payload.get("config_files") or payload.get("config_reg_keys"):
                profile.sandbox = "config_backup"
                profile.config_backup.files = [str(p) for p in payload.get("config_files") or []]
                profile.config_backup.reg_keys = [str(k) for k in payload.get("config_reg_keys") or []]
            if payload.get("reg_base_key"):
                profile.firebird_sky.reg_base_key = str(payload["reg_base_key"])
            if payload.get("fb_port"):
                profile.firebird_sky.fb_port = int(payload["fb_port"])
            if payload.get("xml_name"):
                profile.firebird_sky.xml_name = str(payload["xml_name"])
            if payload.get("seed_files"):
                profile.sandbox = "tempdir"
                profile.tempdir.seed_files = [str(p) for p in payload["seed_files"]]
            if payload.get("isolate_appdata"):
                if profile.sandbox == "none":
                    profile.sandbox = "tempdir"
                profile.tempdir.isolate_appdata = True

            if not profile.exe_path:
                raise ValueError("Parametro 'exe_path' (ou --exe / --profile com exe_path) e obrigatorio.")

            exe_candidate = pathlib.Path(profile.exe_path)
            if exe_candidate.is_file():
                exe_str = str(exe_candidate.resolve())
                default_cwd = str(exe_candidate.resolve().parent)
            else:
                import shutil

                resolved = shutil.which(profile.exe_path)
                if not resolved:
                    raise FileNotFoundError(f"Executavel nao encontrado: {profile.exe_path}")
                exe_str = resolved
                default_cwd = str(pathlib.Path(resolved).parent)

            self.profile = profile
            self.no_steal = bool(profile.no_steal)
            self.sandbox = create_sandbox(profile)
            sb_info = self.sandbox.prepare()

            extra_args = [str(a) for a in payload.get("extra_args", payload.get("args", []))]
            cmd = [exe_str, *self.sandbox.launch_args(), *profile.args, *extra_args]

            env = os.environ.copy()
            env.update(self.sandbox.launch_env())
            env.update(profile.env)

            cwd = profile.cwd or self.sandbox.launch_cwd() or default_cwd
            desktop_info: dict[str, Any] | None = None
            if use_isolated:
                desk = IsolatedDesktop()
                desktop_info = desk.create()
                if not desk.attach_current_thread():
                    desk.close()
                    raise OSError(f"SetThreadDesktop falhou ao anexar worker ao desktop isolado {desk.full_name!r}.")
                self.isolated_desktop = desk
                self.proc = None
                self.root_pid = desk.launch_process(cmd, cwd=cwd, env=env)
            else:
                popen_kwargs: dict[str, Any] = {"cwd": cwd, "env": env}
                if self.no_steal and hasattr(subprocess, "STARTUPINFO"):
                    si = subprocess.STARTUPINFO()
                    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                    si.wShowWindow = SW_SHOWNOACTIVATE
                    popen_kwargs["startupinfo"] = si
                self.proc = subprocess.Popen(cmd, **popen_kwargs)
                self.root_pid = int(self.proc.pid)
            self.attached = False
            if bool(payload.get("use_job_object", True)):
                try:
                    job = WindowsJobObject()
                    if job.assign_pid(self.root_pid):
                        self.job_object = job
                    else:
                        job.close()
                except Exception:  # noqa: BLE001
                    self.job_object = None
            self.perf.reset()
            self.uipi_info = check_uipi_mismatch(self.root_pid)
            self._elements_cache.clear()
            self._prev_elements_cache.clear()
            self.recorded_steps.append(
                {
                    "action": "start",
                    "exe_path": exe_str,
                    "args": [*profile.args, *extra_args],
                    "sandbox": profile.sandbox,
                    "isolated_desktop": use_isolated,
                    "no_steal": self.no_steal,
                    "wait_s": float(payload.get("wait_s", 2.0)),
                }
            )
            return exe_str, cmd, desktop_info, sb_info

        exe_str, cmd, desktop_info, sb_info = self.worker.submit(_launch)

        # Sleep OUTSIDE the STA worker so live_frame / PiP / MJPEG stream stays 100% responsive during app boot!
        wait_s = float(payload.get("wait_s", 2.0))
        if wait_s > 0:
            time.sleep(wait_s)

        def _post_launch() -> dict[str, Any]:
            if payload.get("record_video"):
                def _cap_vid():
                    if not self._is_target_alive():
                        return None
                    wins_v = enum_all_windows(pids=self._active_pids())
                    if not wins_v:
                        return None
                    _, _, im = capture_window_image(wins_v[0]["hwnd"], crop_dwm=True)
                    return im

                self.video_recorder = SessionVideoRecorder(
                    capture_fn=_cap_vid,
                    out_dir=self.out_dir,
                    fps=float(payload.get("video_fps", 3.0)),
                )
                self.video_recorder.start()

            perf_sample = self.perf.record("start", self._active_pids())
            snap = self._inspect_sync(
                capture=bool(payload.get("capture", True)),
                annotate=bool(payload.get("annotate", True)),
                grid=bool(payload.get("grid", False)),
                ocr_enrich=bool(payload.get("ocr_enrich", False)),
                prefer_gpu=bool(payload.get("prefer_gpu", False)),
                max_depth=4,
                max_nodes=100,
                include_uia=not bool(payload.get("fast", False)),
            )
            self._record_event("start", f"Iniciado {pathlib.Path(exe_str).name} (PID={self.root_pid})", snap=snap)
            return {
                "started": True,
                "pid": self.root_pid,
                "exe": exe_str,
                "cmd": redact_command(cmd),
                "desktop": desktop_info or {"name": get_current_desktop_name()},
                "uipi": self.uipi_info,
                "perf": perf_sample,
                "sandbox": sb_info,
                **snap,
            }

        return self.worker.submit(_post_launch)

    def attach(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Attach to an already-running Windows application by PID, process name, window title, or class."""

        def _do() -> dict[str, Any]:
            if self.root_pid is not None or self.sandbox is not None:
                self._cleanup_sync()

            target_pid: int | None = None
            if payload.get("pid"):
                target_pid = int(payload["pid"])
                if not is_pid_alive(target_pid):
                    raise RuntimeError(f"PID {target_pid} nao esta em execucao.")
            elif payload.get("process_name"):
                pids = find_pids_by_name(str(payload["process_name"]))
                if not pids:
                    raise RuntimeError(f"Nenhum processo encontrado com nome {payload['process_name']!r}.")
                # Prefer a PID that currently owns a visible window
                wins = enum_all_windows(pids=set(pids))
                target_pid = wins[0]["pid"] if wins else pids[0]
            else:
                cls = payload.get("window_cls") or payload.get("cls")
                title = payload.get("window_title") or payload.get("title")
                if not cls and not title:
                    raise ValueError("Informe --pid, --process, --cls ou --title para attach.")
                wins = enum_all_windows()
                for w in wins:
                    cls_ok = True if not cls else cls.lower() in w["cls"].lower()
                    tit_ok = True if not title else title.lower() in w["title"].lower()
                    if cls_ok and tit_ok:
                        target_pid = int(w["pid"])
                        break
                if target_pid is None:
                    raise RuntimeError(f"Nenhuma janela aberta encontrada para cls={cls!r}, title={title!r}.")

            eff_no_steal = bool(payload["no_steal"]) if "no_steal" in payload else bool(WinGuiSettings.load().no_steal)
            self.profile = AppProfile(
                input_mode=str(payload.get("input_mode", "auto")),
                no_steal=eff_no_steal,
                auto_wait_s=float(payload.get("auto_wait_s", 0.0)),
            )
            self.no_steal = eff_no_steal
            self.sandbox = NoneSandbox()
            self.sandbox.prepare()
            self.proc = None
            self.root_pid = target_pid
            self.attached = True
            self.perf.reset()
            self.uipi_info = check_uipi_mismatch(self.root_pid)
            self._elements_cache.clear()
            self._prev_elements_cache.clear()
            perf_sample = self.perf.record("attach", self._active_pids())

            snap = self._inspect_sync(
                capture=bool(payload.get("capture", True)),
                annotate=bool(payload.get("annotate", True)),
                grid=bool(payload.get("grid", False)),
                max_depth=4,
                max_nodes=100,
            )
            self._record_event("attach", f"Conectado ao PID={self.root_pid}", snap=snap)
            return {"attached": True, "pid": self.root_pid, "uipi": self.uipi_info, "perf": perf_sample, **snap}

        return self.worker.submit(_do)

    def _inspect_sync(
        self,
        capture: bool = True,
        annotate: bool = True,
        grid: bool = False,
        grid_step: int = 100,
        window_cls: str | None = None,
        window_title: str | None = None,
        max_depth: int = 5,
        max_nodes: int = 120,
        include_raw_trees: bool = True,
        allow_screen_fallback: bool = False,
        prefer_gpu: bool = False,
        ocr_enrich: bool = False,
        add_unmatched_ocr: bool = False,
        include_delta: bool = False,
        compact_elements_only: bool = False,
        include_uia: bool = True,
    ) -> dict[str, Any]:
        pids = self._require_pids()
        wins = enum_all_windows(pids=pids)
        crashes = detect_crashes_in_windows(wins, target_pids=pids)
        mad_except = any(c["detector"] == "madexcept" for c in crashes)

        results: list[dict[str, Any]] = []
        for w in wins:
            if window_cls and window_cls.lower() not in w["cls"].lower():
                continue
            if window_title and window_title.lower() not in w["title"].lower():
                continue
            entry = dict(w)
            prev_els = self._elements_cache.get(w["hwnd"], [])
            elements, win32_children, uia_lines = collect_elements(
                w["hwnd"], max_depth=max_depth, max_nodes=max_nodes, include_uia=include_uia
            )

            img = None
            shot = None
            if capture:
                shot = self._next_shot_path(w["cls"])
                ok, strategy, ext, img = capture_window_png(
                    w["hwnd"],
                    shot,
                    crop_dwm=True,
                    allow_screen_fallback=allow_screen_fallback,
                    prefer_gpu=prefer_gpu,
                )
                if self.policy.redact_passwords_in_images and img is not None:
                    redacted = redact_password_regions(img, elements)
                    if redacted is not img:
                        img = redacted
                        img.save(shot)
                entry["screenshot"] = str(shot)
                entry["capture_ok"] = ok
                entry["print_window_ok"] = ok  # backward compat
                entry["capture_strategy"] = strategy
                entry["rgb_extrema"] = ext

            # Fuse native Windows WinRT OCR labels into unlabeled owner-drawn controls
            if ocr_enrich or add_unmatched_ocr:
                ocr_img = img
                if ocr_img is None:
                    _, _, ocr_img = capture_window_image(w["hwnd"], crop_dwm=True, prefer_gpu=prefer_gpu)
                try:
                    ocr_res = run_windows_ocr(ocr_img, lang="auto")
                    elements = enrich_elements_with_ocr(
                        elements,
                        ocr_res,
                        w["visual_rect"],
                        add_unmatched_ocr=add_unmatched_ocr,
                    )
                    entry["ocr_enriched"] = True
                except Exception as exc:  # noqa: BLE001
                    entry["ocr_enrich_error"] = str(exc)

            self._prev_elements_cache[w["hwnd"]] = prev_els
            self._elements_cache[w["hwnd"]] = elements

            if include_delta and prev_els:
                entry["delta"] = compute_state_delta(prev_els, elements)

            entry["element_count"] = len(elements)
            if compact_elements_only:
                entry["elements_compact"] = format_compact_elements(elements)
            else:
                entry["elements"] = elements
                entry["elements_compact"] = format_compact_elements(elements)

            if capture and shot is not None and img is not None and (annotate or grid):
                ann_path = shot.with_name(shot.stem + "_som.png")
                render_annotated_image(
                    img,
                    elements if annotate else [],
                    show_grid=grid,
                    grid_step=grid_step,
                    out_path=ann_path,
                )
                entry["annotated_screenshot"] = str(ann_path)

            if include_raw_trees:
                entry["win32_children"] = win32_children
                entry["uia_tree"] = uia_lines
            results.append(entry)

        return {
            "pid": self.root_pid,
            "tracked_pids": sorted(pids),
            "window_count": len(results),
            "crash_detected": bool(crashes),
            "mad_except_detected": mad_except,
            "crashes": crashes,
            "windows": results,
        }

    def inspect(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.worker.submit(
            lambda: self._inspect_sync(
                capture=bool(payload.get("capture", True)),
                annotate=bool(payload.get("annotate", True)),
                grid=bool(payload.get("grid", False)),
                grid_step=int(payload.get("grid_step", 100)),
                window_cls=payload.get("window_cls") or payload.get("cls"),
                window_title=payload.get("window_title") or payload.get("title"),
                max_depth=int(payload.get("max_depth", 5)),
                max_nodes=int(payload.get("max_nodes", 120)),
                include_raw_trees=bool(payload.get("include_raw_trees", True)),
                allow_screen_fallback=bool(payload.get("allow_screen_fallback", False)),
                prefer_gpu=bool(payload.get("prefer_gpu", False)),
                ocr_enrich=bool(payload.get("ocr_enrich", False)),
                add_unmatched_ocr=bool(payload.get("add_unmatched_ocr", False)),
                include_delta=bool(payload.get("delta", False)),
                compact_elements_only=bool(payload.get("compact_only", False)),
                include_uia=not bool(payload.get("fast", False)),
            )
        )

    def screenshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        def _do() -> dict[str, Any]:
            w = self._select_target_window(payload)
            fname = payload.get("filename")
            out = pathlib.Path(fname) if (fname and pathlib.Path(fname).is_absolute()) else (
                (self.out_dir / fname) if fname else self._next_shot_path(w["cls"], "shot")
            )
            ok, strategy, ext, img = capture_window_png(
                w["hwnd"],
                out,
                crop_dwm=bool(payload.get("crop_dwm", True)),
                allow_screen_fallback=bool(payload.get("allow_screen_fallback", False)),
                prefer_gpu=bool(payload.get("prefer_gpu", False)),
            )
            ann_str = None
            if payload.get("annotate") or payload.get("grid"):
                elements = self._get_or_collect_elements(w["hwnd"], force_refresh=True) if payload.get("annotate") else []
                ann_path = out.with_name(out.stem + "_som.png")
                render_annotated_image(
                    img,
                    elements,
                    show_grid=bool(payload.get("grid", False)),
                    grid_step=int(payload.get("grid_step", 100)),
                    out_path=ann_path,
                )
                ann_str = str(ann_path)
            self._record_event(
                "screenshot",
                f"{w['cls']} -> {out.name}",
                window_cls=w["cls"],
                screenshot=str(out),
                annotated=ann_str,
            )
            return {
                "window": w,
                "screenshot": str(out),
                "annotated_screenshot": ann_str,
                "capture_ok": ok,
                "print_window_ok": ok,
                "capture_strategy": strategy,
                "rgb_extrema": ext,
            }

        return self.worker.submit(_do)

    def click(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("click", payload)

        def _do() -> dict[str, Any]:
            mode = str(payload.get("input_mode") or self.profile.input_mode or "auto")
            no_steal = bool(payload["no_steal"]) if "no_steal" in payload else self.no_steal
            double = bool(payload.get("double", False))
            right = bool(payload.get("right", False))
            middle = bool(payload.get("middle", False))
            eff_click_mode = "foreground" if mode == "foreground" else "background"
            timeout_s = self._auto_wait_timeout(payload)

            res: dict[str, Any]
            target_desc: str
            w: dict[str, Any]

            # 1. Visual OCR click (--ocr-text) with Auto-Wait
            if payload.get("ocr_text"):
                q = str(payload["ocr_text"])
                t0 = time.time()
                while True:
                    try:
                        w = self._select_target_window(payload)
                        _, _, img = capture_window_image(w["hwnd"], crop_dwm=True)
                        ocr_res = run_windows_ocr(img, lang=str(payload.get("lang", "auto")))
                        matches = find_text_in_ocr(ocr_res, q)
                        if not matches:
                            raise RuntimeError(f"Texto OCR {q!r} nao encontrado na janela {w['cls']}.")
                        m = matches[0]
                        break
                    except Exception as exc:  # noqa: BLE001
                        if time.time() - t0 >= timeout_s:
                            raise exc
                        time.sleep(0.25)
                waited_s = round(time.time() - t0, 3)
                vl, vt, _, _ = get_visual_rect(w["hwnd"])
                sx, sy = vl + m["center_rel"][0], vt + m["center_rel"][1]
                res = click_at_screen(
                    w["hwnd"], sx, sy, double=double, right=right, middle=middle, input_mode=eff_click_mode, no_steal=no_steal
                )
                res["ocr_match"] = m
                if waited_s > 0.05:
                    res["auto_waited_s"] = waited_s
                target_desc = f"ocr:{q!r}"

            # 2. Visual template image click (--image) with Auto-Wait
            elif payload.get("image"):
                tpl = str(payload["image"])
                t0 = time.time()
                while True:
                    try:
                        w = self._select_target_window(payload)
                        _, _, img = capture_window_image(w["hwnd"], crop_dwm=True)
                        found = find_template_in_image(img, tpl, threshold=float(payload.get("threshold", 0.85)))
                        if not found["found"]:
                            raise RuntimeError(f"Imagem template {tpl!r} nao encontrada (score={found['best_score']}).")
                        m = found["matches"][0]
                        break
                    except Exception as exc:  # noqa: BLE001
                        if time.time() - t0 >= timeout_s:
                            raise exc
                        time.sleep(0.25)
                waited_s = round(time.time() - t0, 3)
                vl, vt, _, _ = get_visual_rect(w["hwnd"])
                sx, sy = vl + m["center_rel"][0], vt + m["center_rel"][1]
                res = click_at_screen(
                    w["hwnd"], sx, sy, double=double, right=right, middle=middle, input_mode=eff_click_mode, no_steal=no_steal
                )
                res["image_match"] = m
                if waited_s > 0.05:
                    res["auto_waited_s"] = waited_s
                target_desc = f"image:{pathlib.Path(tpl).name}"

            # 3. Direct relative coordinate click (--x --y)
            elif (
                payload.get("x") is not None
                and payload.get("y") is not None
                and payload.get("ref") is None
                and payload.get("name") is None
                and payload.get("automation_id") is None
                and payload.get("child_hwnd") is None
                and payload.get("child_idx") is None
            ):
                w, waited_s = self._select_target_window_with_wait(payload)
                vl, vt, _, _ = get_visual_rect(w["hwnd"])
                sx, sy = vl + int(payload["x"]), vt + int(payload["y"])
                res = click_at_screen(
                    w["hwnd"], sx, sy, double=double, right=right, middle=middle, input_mode=eff_click_mode, no_steal=no_steal
                )
                if waited_s > 0.05:
                    res["auto_waited_s"] = waited_s
                target_desc = f"({payload['x']},{payload['y']})"

            # 4. Grounded element click with Playwright-style Auto-Wait (--ref / --name / --automation-id / --child-idx / --child-hwnd)
            else:
                t_click0 = time.perf_counter()
                w, el, how, waited_s = self._resolve_window_and_element(payload, require_enabled=not right)
                res = click_grounded_self_healing(
                    w["hwnd"],
                    el,
                    how,
                    pids=self._active_pids(),
                    double=double,
                    right=right,
                    middle=middle,
                    input_mode=mode,
                    self_heal=bool(payload.get("self_heal", True)),
                    no_steal=no_steal,
                )
                if waited_s > 0:
                    res["auto_waited_s"] = waited_s
                self.perf.record("click", self._active_pids(), latency_ms=(time.perf_counter() - t_click0) * 1000.0)
                target_desc = how

            rec_step: dict[str, Any] = {"action": "click", "window_cls": w["cls"]}
            for k in ("name", "automation_id", "ocr_text", "image", "x", "y", "double", "right"):
                if payload.get(k):
                    rec_step[k] = payload[k]
            if not any(k in rec_step for k in ("name", "automation_id", "ocr_text", "image", "x")):
                if res.get("name"):
                    rec_step["name"] = res["name"]
                elif payload.get("ref") is not None:
                    rec_step["ref"] = payload["ref"]
            self.recorded_steps.append(rec_step)

            if res.get("screen_xy"):
                self.last_click = {"screen_xy": res["screen_xy"], "ts": time.time()}
            if res.get("target_hwnd"):
                self.last_target_hwnd = int(res["target_hwnd"])
            return w, res, target_desc

        w, res, target_desc = self.worker.submit(_do)
        wait_after = float(payload.get("wait_after", 0.6))
        if wait_after > 0:
            time.sleep(wait_after)
        out: dict[str, Any] = {"action": "click", "window": w, "detail": res}
        snap = None
        if payload.get("capture", True):
            snap = self.worker.submit(
                lambda: self._inspect_sync(
                    capture=True,
                    annotate=bool(payload.get("annotate", True)),
                    max_depth=4,
                    max_nodes=80,
                    include_raw_trees=False,
                    include_uia=not bool(payload.get("fast", False)),
                )
            )
            out["state"] = snap
        self._record_event("click", f"{w['cls']} -> {target_desc}", window_cls=w["cls"], snap=snap)
        return out

    def hover(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("hover", payload)

        def _do() -> dict[str, Any]:
            w = self._select_target_window(payload)
            mode = str(payload.get("input_mode") or self.profile.input_mode or "background")
            no_steal = bool(payload["no_steal"]) if "no_steal" in payload else self.no_steal
            eff = "foreground" if mode == "foreground" else "background"
            if payload.get("x") is not None and payload.get("y") is not None:
                vl, vt, _, _ = get_visual_rect(w["hwnd"])
                sx, sy = vl + int(payload["x"]), vt + int(payload["y"])
                desc = f"({payload['x']},{payload['y']})"
            else:
                elements = self._get_or_collect_elements(w["hwnd"], force_refresh=payload.get("ref") is None)
                el, desc = resolve_element(
                    elements,
                    ref=payload.get("ref"),
                    name=payload.get("name"),
                    automation_id=payload.get("automation_id"),
                )
                sx, sy = el["center_screen"]
            res = hover_at_screen(w["hwnd"], sx, sy, input_mode=eff, no_steal=no_steal)
            self.last_click = {"screen_xy": [sx, sy], "ts": time.time()}
            wait_after = float(payload.get("wait_after", 0.3))
            if wait_after > 0:
                time.sleep(wait_after)
            out: dict[str, Any] = {"action": "hover", "window": w, "detail": res}
            snap = None
            if payload.get("capture", True):
                snap = self._inspect_sync(capture=True, annotate=False, include_raw_trees=False)
                out["state"] = snap
            self._record_event("hover", f"{w['cls']} -> {desc}", window_cls=w["cls"], snap=snap)
            return out

        return self.worker.submit(_do)

    def drag(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("drag", payload)

        def _do() -> dict[str, Any]:
            w = self._select_target_window(payload)
            mode = str(payload.get("input_mode") or self.profile.input_mode or "background")
            no_steal = bool(payload["no_steal"]) if "no_steal" in payload else self.no_steal
            eff = "foreground" if mode == "foreground" else "background"
            vl, vt, _, _ = get_visual_rect(w["hwnd"])

            if payload.get("from_ref") is not None:
                elements = self._get_or_collect_elements(w["hwnd"], force_refresh=False)
                el1, _ = resolve_element(elements, ref=payload["from_ref"])
                sx1, sy1 = el1["center_screen"]
            else:
                sx1, sy1 = vl + int(payload["x1"]), vt + int(payload["y1"])

            if payload.get("to_ref") is not None:
                elements = self._get_or_collect_elements(w["hwnd"], force_refresh=False)
                el2, _ = resolve_element(elements, ref=payload["to_ref"])
                sx2, sy2 = el2["center_screen"]
            else:
                sx2, sy2 = vl + int(payload["x2"]), vt + int(payload["y2"])

            res = drag_between_screen(
                w["hwnd"],
                sx1,
                sy1,
                sx2,
                sy2,
                steps=int(payload.get("steps", 12)),
                duration_s=float(payload.get("duration_s", 0.25)),
                right=bool(payload.get("right", False)),
                input_mode=eff,
                no_steal=no_steal,
            )
            self.last_click = {"screen_xy": [sx2, sy2], "ts": time.time()}
            wait_after = float(payload.get("wait_after", 0.5))
            if wait_after > 0:
                time.sleep(wait_after)
            out: dict[str, Any] = {"action": "drag", "window": w, "detail": res}
            snap = None
            if payload.get("capture", True):
                snap = self._inspect_sync(capture=True, annotate=True, include_raw_trees=False)
                out["state"] = snap
            self._record_event("drag", f"{w['cls']} ({sx1},{sy1})->({sx2},{sy2})", window_cls=w["cls"], snap=snap)
            return out

        return self.worker.submit(_do)

    def scroll(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("scroll", payload)

        def _do() -> dict[str, Any]:
            w = self._select_target_window(payload)
            mode = str(payload.get("input_mode") or self.profile.input_mode or "background")
            no_steal = bool(payload["no_steal"]) if "no_steal" in payload else self.no_steal
            eff = "foreground" if mode == "foreground" else "background"
            delta = int(payload.get("delta", -3))
            horizontal = bool(payload.get("horizontal", False))
            sx = sy = None
            if payload.get("x") is not None and payload.get("y") is not None:
                vl, vt, _, _ = get_visual_rect(w["hwnd"])
                sx, sy = vl + int(payload["x"]), vt + int(payload["y"])
            elif payload.get("ref") is not None or payload.get("name"):
                elements = self._get_or_collect_elements(w["hwnd"], force_refresh=payload.get("ref") is None)
                el, _ = resolve_element(elements, ref=payload.get("ref"), name=payload.get("name"))
                sx, sy = el["center_screen"]

            res = scroll_at_screen(
                w["hwnd"], delta, screen_x=sx, screen_y=sy, horizontal=horizontal, input_mode=eff, no_steal=no_steal
            )
            if sx is not None and sy is not None:
                self.last_click = {"screen_xy": [sx, sy], "ts": time.time()}
            wait_after = float(payload.get("wait_after", 0.4))
            if wait_after > 0:
                time.sleep(wait_after)
            out: dict[str, Any] = {"action": "scroll", "window": w, "detail": res}
            snap = None
            if payload.get("capture", True):
                snap = self._inspect_sync(capture=True, annotate=True, include_raw_trees=False)
                out["state"] = snap
            self._record_event("scroll", f"{w['cls']} delta={delta} horiz={horizontal}", window_cls=w["cls"], snap=snap)
            return out

        return self.worker.submit(_do)

    def type_text(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("type", payload)

        def _do() -> tuple[dict[str, Any], dict[str, Any], str]:
            text = str(payload.get("text", ""))
            secret = bool(payload.get("secret", False))
            mode = str(payload.get("mode", "auto"))
            click_first = bool(payload.get("click_first", True))
            silent = bool(payload.get("silent", False))
            no_steal = bool(payload["no_steal"]) if "no_steal" in payload else self.no_steal

            # Ultra-fast path for live interactive remote typing directly to a known child HWND
            direct_hwnd = payload.get("child_hwnd")
            if direct_hwnd is None and payload.get("use_last_target") and self.last_target_hwnd and u32.IsWindow(self.last_target_hwnd):
                direct_hwnd = self.last_target_hwnd
            if direct_hwnd is not None and not any(
                payload.get(k) is not None for k in ("ref", "name", "automation_id", "control_type", "child_idx")
            ):
                thw = int(direct_hwnd)
                res = type_into(
                    thw,
                    text=text,
                    clear=bool(payload.get("clear", False if not click_first else True)),
                    mode="char" if mode == "auto" and not click_first else mode,
                    press_enter=bool(payload.get("press_enter", False)),
                    no_steal=no_steal,
                    click_first=click_first,
                )
                self.last_target_hwnd = thw
                preview = "***" if secret else text
                w_stub = {"hwnd": thw, "cls": res.get("cls", "")}
                return w_stub, res, preview

            el = None
            how = ""
            waited_s = 0.0
            has_selector = any(
                payload.get(k) is not None
                for k in ("ref", "name", "automation_id", "control_type", "child_hwnd", "child_idx")
            )
            if has_selector:
                w, el, how, waited_s = self._resolve_window_and_element(payload, require_enabled=True)
            else:
                w, waited_s = self._select_target_window_with_wait(payload)

            t_type0 = time.perf_counter()
            res = type_into_grounded_element(
                w["hwnd"],
                text=text,
                el=el,
                how=how,
                x=payload.get("x"),
                y=payload.get("y"),
                clear=bool(payload.get("clear", True)),
                mode=mode,
                press_enter=bool(payload.get("press_enter", False)),
                no_steal=no_steal,
                click_first=click_first,
            )
            if waited_s > 0:
                res["auto_waited_s"] = waited_s
            self.perf.record("type", self._active_pids(), latency_ms=(time.perf_counter() - t_type0) * 1000.0)
            if res.get("screen_xy"):
                self.last_click = {"screen_xy": res["screen_xy"], "ts": time.time()}
            if res.get("target_hwnd"):
                self.last_target_hwnd = int(res["target_hwnd"])
            preview = "***" if secret else text
            if not silent:
                rec_type: dict[str, Any] = {
                    "action": "type",
                    "window_cls": w["cls"],
                    "text": "***" if secret else text,
                    "secret": secret,
                    "mode": mode,
                }
                for k in ("name", "automation_id", "control_type", "x", "y", "press_enter"):
                    if payload.get(k):
                        rec_type[k] = payload[k]
                if payload.get("ref") is not None and not any(k in rec_type for k in ("name", "automation_id", "control_type", "x")):
                    rec_type["ref"] = payload["ref"]
                self.recorded_steps.append(rec_type)
            return w, res, preview

        w, res, preview = self.worker.submit(_do)
        wait_after = float(payload.get("wait_after", 0.0 if payload.get("silent") else 0.4))
        if wait_after > 0:
            time.sleep(wait_after)
        out: dict[str, Any] = {
            "action": "type",
            "text_preview": preview,
            "window": w,
            "detail": res,
        }
        snap = None
        if payload.get("capture", True):
            snap = self.worker.submit(
                lambda: self._inspect_sync(
                    capture=True,
                    annotate=True,
                    include_raw_trees=False,
                    include_uia=not bool(payload.get("fast", False)),
                )
            )
            out["state"] = snap
        if not payload.get("silent"):
            self._record_event("type", f"{w['cls']} <- {preview!r}", window_cls=w["cls"], snap=snap)
        return out

    def key(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("key", payload)

        def _do() -> tuple[dict[str, Any], dict[str, Any], str]:
            mode = str(payload.get("input_mode") or self.profile.input_mode or "background")
            eff = "foreground" if mode == "foreground" else "background"
            key_name = str(payload.get("key", ""))
            no_steal = bool(payload["no_steal"]) if "no_steal" in payload else self.no_steal
            silent = bool(payload.get("silent", False))

            direct_hwnd = payload.get("child_hwnd")
            if direct_hwnd is None and payload.get("use_last_target") and self.last_target_hwnd and u32.IsWindow(self.last_target_hwnd):
                direct_hwnd = self.last_target_hwnd
            if direct_hwnd is not None and payload.get("ref") is None:
                target = int(direct_hwnd)
                res = send_key(target, key_name, input_mode=eff, no_steal=no_steal)
                w = {"hwnd": target, "cls": ""}
            else:
                w = self._select_target_window(payload)
                target = w["hwnd"]
                if payload.get("ref") is not None:
                    elements = self._get_or_collect_elements(w["hwnd"], force_refresh=False)
                    el, _ = resolve_element(elements, ref=payload["ref"])
                    if el.get("hwnd"):
                        target = int(el["hwnd"])
                res = send_key(target, key_name, input_mode=eff, no_steal=no_steal)

            if not silent:
                self.recorded_steps.append({"action": "key", "window_cls": w["cls"], "key": key_name})
            return w, res, key_name

        w, res, key_name = self.worker.submit(_do)
        wait_after = float(payload.get("wait_after", 0.0 if payload.get("silent") else 0.5))
        if wait_after > 0:
            time.sleep(wait_after)
        out: dict[str, Any] = {"action": "key", "window": w, "detail": res}
        snap = None
        if payload.get("capture", True):
            snap = self.worker.submit(
                lambda: self._inspect_sync(
                    capture=True,
                    annotate=True,
                    include_raw_trees=False,
                    include_uia=not bool(payload.get("fast", False)),
                )
            )
            out["state"] = snap
        if not payload.get("silent"):
            self._record_event("key", f"{w['cls']} -> {key_name}", window_cls=w["cls"], snap=snap)
        return out

    def menu(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("menu", payload)

        def _do() -> dict[str, Any]:
            w = self._select_target_window(payload)
            pids = self._require_pids()
            action = str(
                payload.get("menu_action")
                or payload.get("op")
                or payload.get("action")
                or ("invoke" if payload.get("path") else "list")
            )
            if action == "list":
                items = list_menu_items(w["hwnd"])
                return {"action": "menu_list", "window": w, "items": items}
            if action == "invoke":
                path = str(payload.get("path", "")).strip()
                res = invoke_menu_item(pids, w["hwnd"], path)
                wait_after = float(payload.get("wait_after", 0.8))
                if wait_after > 0:
                    time.sleep(wait_after)
                out: dict[str, Any] = {"action": "menu_invoke", "window": w, "detail": res}
                snap = None
                if payload.get("capture", True):
                    snap = self._inspect_sync(capture=True, annotate=True, include_raw_trees=False)
                    out["state"] = snap
                self._record_event("menu", f"{w['cls']} -> {path}", window_cls=w["cls"], snap=snap)
                return out
            raise ValueError(f"Acao de menu desconhecida: {action!r}")

        return self.worker.submit(_do)

    def window(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("window", payload)

        def _do() -> dict[str, Any]:
            w = self._select_target_window(payload)
            act = str(payload.get("window_action") or payload.get("op") or payload.get("action") or "focus")
            no_steal = bool(payload["no_steal"]) if "no_steal" in payload else self.no_steal
            res = manage_window(
                w["hwnd"],
                action=act,
                x=payload.get("x"),
                y=payload.get("y"),
                w=payload.get("w"),
                h=payload.get("h"),
                no_steal=no_steal,
            )
            out: dict[str, Any] = {"action": "window", "window": w, "detail": res}
            snap = None
            if payload.get("capture", True) and act not in ("close", "minimize"):
                snap = self._inspect_sync(capture=True, annotate=True, include_raw_trees=False)
                out["state"] = snap
            self._record_event("window", f"{w['cls']} -> {act} {res.get('w')}x{res.get('h')}", window_cls=w["cls"], snap=snap)
            return out

        return self.worker.submit(_do)

    def ocr(self, payload: dict[str, Any]) -> dict[str, Any]:
        def _do() -> dict[str, Any]:
            if payload.get("image"):
                res = run_windows_ocr(str(payload["image"]), lang=str(payload.get("lang", "auto")))
                win_info = None
            else:
                w = self._select_target_window(payload)
                _, _, img = capture_window_image(w["hwnd"], crop_dwm=True)
                res = run_windows_ocr(img, lang=str(payload.get("lang", "auto")))
                win_info = w
            out: dict[str, Any] = {"window": win_info, **res}
            if payload.get("query"):
                out["query"] = str(payload["query"])
                out["matches"] = find_text_in_ocr(res, str(payload["query"]))
            return out

        return self.worker.submit(_do)

    def find_image(self, payload: dict[str, Any]) -> dict[str, Any]:
        def _do() -> dict[str, Any]:
            tpl = payload.get("template") or payload.get("image")
            if not tpl:
                raise ValueError("Parametro 'template' (ou 'image') e obrigatorio.")
            w = self._select_target_window(payload)
            _, _, img = capture_window_image(w["hwnd"], crop_dwm=True)
            res = find_template_in_image(
                img,
                str(tpl),
                threshold=float(payload.get("threshold", 0.85)),
                max_matches=int(payload.get("max_matches", 5)),
                multi_scale=bool(payload.get("multi_scale", False)),
                scales=payload.get("scales"),
            )
            return {"window": w, **res}

        return self.worker.submit(_do)

    def diff(self, payload: dict[str, Any]) -> dict[str, Any]:
        def _do() -> dict[str, Any]:
            baseline = payload.get("baseline")
            if not baseline:
                raise ValueError("Parametro 'baseline' e obrigatorio.")
            ignore_rects = list(payload.get("ignore_rects") or [])
            auto_masked: list[list[int]] = []
            if payload.get("current"):
                cur_source: Any = str(payload["current"])
                cls_tag = "diff"
                win_info = None
            else:
                w = self._select_target_window(payload)
                _, _, cur_source = capture_window_image(w["hwnd"], crop_dwm=bool(payload.get("crop_dwm", True)))
                if payload.get("auto_mask_dynamic"):
                    time.sleep(0.35)
                    _, _, cur2 = capture_window_image(w["hwnd"], crop_dwm=bool(payload.get("crop_dwm", True)))
                    auto_masked = detect_dynamic_rects([cur_source, cur2], channel_tolerance=int(payload.get("channel_tolerance", 8)))
                    ignore_rects.extend(auto_masked)
                cls_tag = w["cls"]
                win_info = w
            out_path = pathlib.Path(payload["out_path"]) if payload.get("out_path") else self._next_shot_path(cls_tag, "diff")
            res = compare_images(
                baseline=str(baseline),
                current=cur_source,
                max_diff_ratio=float(payload.get("max_diff_ratio", 0.01)),
                channel_tolerance=int(payload.get("channel_tolerance", 8)),
                ignore_rects=ignore_rects or None,
                diff_out_path=out_path,
                max_shift_px=int(payload.get("max_shift_px", 0)),
                min_ssim=float(payload["min_ssim"]) if payload.get("min_ssim") is not None else None,
            )
            self._record_event(
                "diff",
                f"diff={res['diff_ratio'] * 100:.2f}% SSIM={res['ssim']:.3f} ({'PASS' if res['passed'] else 'FAIL'})",
                window_cls=cls_tag,
                passed=res["passed"],
                diff_png=res.get("diff_png"),
            )
            return {"window": win_info, "auto_masked_rects": auto_masked, **res}

        return self.worker.submit(_do)

    def crop(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Crop & optionally magnify a sub-region or element rect (magnifying glass for fine UI inspection)."""

        def _do() -> dict[str, Any]:
            w = self._select_target_window(payload)
            _, _, img = capture_window_image(w["hwnd"], crop_dwm=True, prefer_gpu=bool(payload.get("prefer_gpu", False)))
            if payload.get("rect") and len(payload["rect"]) == 4:
                rect = [int(v) for v in payload["rect"]]
            elif all(payload.get(k) is not None for k in ("x1", "y1", "x2", "y2")):
                rect = [int(payload["x1"]), int(payload["y1"]), int(payload["x2"]), int(payload["y2"])]
            elif payload.get("ref") is not None or payload.get("name"):
                elements = self._get_or_collect_elements(w["hwnd"], force_refresh=payload.get("ref") is None)
                el, _ = resolve_element(elements, ref=payload.get("ref"), name=payload.get("name"))
                pad = int(payload.get("pad", 12))
                r = el["rel_rect"]
                rect = [r[0] - pad, r[1] - pad, r[2] + pad, r[3] + pad]
            else:
                raise ValueError("Informe rect=[x1,y1,x2,y2], x1/y1/x2/y2, ref ou name para crop.")

            out_path = self._next_shot_path(w["cls"], "crop")
            cropped_img, meta = crop_window_region(img, rect, zoom=float(payload.get("zoom", 1.0)), out_path=out_path)
            out: dict[str, Any] = {"window": w, **meta}
            if payload.get("run_ocr"):
                out["ocr"] = run_windows_ocr(cropped_img, lang=str(payload.get("lang", "auto")))
            self._record_event("crop", f"{w['cls']} rect={meta['source_rect']} zoom={meta['zoom']}x", window_cls=w["cls"], screenshot=str(out_path))
            return out

        return self.worker.submit(_do)

    def lint(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Run automated Visual Layout Linter on the active window."""

        def _do() -> dict[str, Any]:
            w = self._select_target_window(payload)
            _, _, img = capture_window_image(w["hwnd"], crop_dwm=True)
            elements, _, _ = collect_elements(w["hwnd"], max_depth=5, max_nodes=140, include_text_labels=True)
            ocr_res = run_windows_ocr(img) if payload.get("use_ocr", False) else None
            out_path = self._next_shot_path(w["cls"], "lint")
            res = lint_window_layout(
                w,
                elements,
                img,
                ocr_result=ocr_res,
                out_path=out_path,
                check_contrast=bool(payload.get("check_contrast", True)),
                check_alignment=bool(payload.get("check_alignment", True)),
            )
            self._record_event(
                "lint",
                f"Layout: {res['error_count']} erros, {res['warning_count']} avisos, {res['info_count']} infos",
                window_cls=w["cls"],
                passed=res["passed"],
                diff_png=res.get("lint_png"),
            )
            return res

        return self.worker.submit(_do)

    def select_option(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("select", payload)

        def _do() -> dict[str, Any]:
            option = str(payload.get("option", "")).strip()
            if not option:
                raise ValueError("Parametro 'option' e obrigatorio.")
            w, el, how, waited_s = self._resolve_window_and_element(payload, require_enabled=True)
            detail = semantic_select_option(w["hwnd"], el, option)
            if waited_s > 0:
                detail["auto_waited_s"] = waited_s
            self.recorded_steps.append({"action": "select", "window_cls": w["cls"], "name": el.get("name") or payload.get("name"), "option": option})
            snap = self._inspect_sync(capture=True, annotate=True, include_raw_trees=False) if payload.get("capture", True) else None
            self._record_event("select", f"{w['cls']} ({how}) -> {option!r}", window_cls=w["cls"], snap=snap)
            out: dict[str, Any] = {"action": "select", "window": w, "detail": detail}
            if snap:
                out["state"] = snap
            return out

        return self.worker.submit(_do)

    def set_checkbox(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("checkbox", payload)

        def _do() -> dict[str, Any]:
            checked = bool(payload.get("checked", True))
            w, el, how, waited_s = self._resolve_window_and_element(
                payload, default_control_type="CheckBox", require_enabled=True
            )
            detail = semantic_set_checkbox(w["hwnd"], el, checked=checked)
            if waited_s > 0:
                detail["auto_waited_s"] = waited_s
            self.recorded_steps.append({"action": "checkbox", "window_cls": w["cls"], "name": el.get("name") or payload.get("name"), "checked": checked})
            snap = self._inspect_sync(capture=True, annotate=True, include_raw_trees=False) if payload.get("capture", True) else None
            self._record_event("checkbox", f"{w['cls']} ({how}) -> checked={checked}", window_cls=w["cls"], snap=snap)
            out: dict[str, Any] = {"action": "checkbox", "window": w, "detail": detail}
            if snap:
                out["state"] = snap
            return out

        return self.worker.submit(_do)

    def read_table(self, payload: dict[str, Any]) -> dict[str, Any]:
        def _do() -> dict[str, Any]:
            w = self._select_target_window(payload)
            el = None
            if any(payload.get(k) is not None for k in ("ref", "name", "automation_id")):
                elements = self._get_or_collect_elements(w["hwnd"], force_refresh=payload.get("ref") is None)
                el, _ = resolve_element(elements, ref=payload.get("ref"), name=payload.get("name"), automation_id=payload.get("automation_id"))
            res = semantic_read_table(
                w["hwnd"],
                el=el,
                use_ocr_fallback=bool(payload.get("use_ocr_fallback", True)),
                max_rows=int(payload.get("max_rows", 100)),
            )
            return {"window": w, **res}

        return self.worker.submit(_do)

    def file_dialog(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("file_dialog", payload)

        def _do() -> dict[str, Any]:
            fp = str(payload.get("file_path") or payload.get("path") or "").strip()
            if not fp:
                raise ValueError("Parametro 'file_path' (ou 'path') e obrigatorio.")
            res = handle_file_dialog(self._require_pids(), fp, confirm_button=payload.get("confirm_button"))
            self.recorded_steps.append({"action": "file_dialog", "file_path": fp, "confirm_button": payload.get("confirm_button")})
            self._record_event("file_dialog", f"Arquivo: {pathlib.Path(fp).name}")
            return res

        return self.worker.submit(_do)

    def clipboard(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("clipboard", payload)

        def _do() -> dict[str, Any]:
            act = str(payload.get("clipboard_action") or payload.get("op") or payload.get("action") or ("set" if "text" in payload and payload["text"] is not None else "get")).lower()
            secret = bool(payload.get("secret", False))
            if act == "set":
                text = str(payload.get("text", ""))
                res = clipboard_set(text)
                self._record_event("clipboard:set", f"Clipboard definido ({'***' if secret else f'{len(text)} chars'})")
                if secret:
                    res = {**res, "text_preview": "***"}
                return res
            val = clipboard_get()
            self._record_event("clipboard:get", f"Clipboard lido ({'***' if secret else f'{len(val)} chars'})")
            return {"text": "***" if secret else val, "length": len(val)}

        return self.worker.submit(_do)

    def export_scenario(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("export_scenario", payload)
        name = str(payload.get("name") or f"recorded_{time.strftime('%Y%m%d_%H%M%S')}")
        raw_out = payload.get("out_path") or (self.out_dir / f"{name}.json")
        out_path = self.policy.validate_write_path(raw_out, default_root=self.out_dir)
        return export_recorded_scenario(
            name=name,
            recorded_steps=self.recorded_steps,
            out_path=out_path,
            append_no_crash=bool(payload.get("append_no_crash", True)),
        )

    def responsive_audit(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("responsive_audit", payload)

        def _do() -> dict[str, Any]:
            w = self._select_target_window(payload)
            res = run_responsive_audit(
                self,
                w,
                viewports=payload.get("viewports"),
                use_ocr=bool(payload.get("use_ocr", False)),
                restore_original=bool(payload.get("restore_original", True)),
            )
            self._record_event(
                "responsive_audit",
                f"{w['cls']}: {res['viewports_tested']} viewports, {res['total_errors']} erros, {res['total_warnings']} avisos",
                window_cls=w["cls"],
                passed=res["passed"],
            )
            return res

        return self.worker.submit(_do)

    def a11y_audit(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("a11y_audit", payload)

        def _do() -> dict[str, Any]:
            w = self._select_target_window(payload)
            res = run_a11y_audit(
                w,
                max_tabs=int(payload.get("max_tabs", 25)),
                check_tab_order=bool(payload.get("check_tab_order", True)),
            )
            self._record_event(
                "a11y_audit",
                f"{w['cls']}: {res['error_count']} erros, {res['warning_count']} avisos, {res['unique_tab_stops']} tab-stops",
                window_cls=w["cls"],
                passed=res["passed"],
            )
            return res

        return self.worker.submit(_do)

    def perf_summary(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        def _do() -> dict[str, Any]:
            if self._is_target_alive():
                self.perf.record("perf_check", self._active_pids())
            return {"uipi": self.uipi_info, **self.perf.summary()}

        return self.worker.submit(_do)

    def approve_baseline(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Approve/update a visual baseline PNG from a captured screenshot or live window capture."""
        self._check_policy("approve_baseline", payload)

        def _do() -> dict[str, Any]:
            baseline = payload.get("baseline")
            if not baseline:
                raise InvalidArgumentError("Parametro 'baseline' e obrigatorio.")
            dst = self.policy.validate_write_path(str(baseline), default_root=self.out_dir)
            dst.parent.mkdir(parents=True, exist_ok=True)
            if payload.get("current"):
                src = pathlib.Path(str(payload["current"])).resolve()
                if not src.is_file():
                    raise FileNotFoundError(f"Imagem atual nao encontrada: {src}")
                shutil.copy2(src, dst)
                source_desc = str(src)
            else:
                w = self._select_target_window(payload)
                _, _, img = capture_window_image(w["hwnd"], crop_dwm=True)
                img.save(dst)
                source_desc = f"live:{w['cls']}"
            self._record_event("approve_baseline", f"Baseline atualizada: {dst.name}")
            return {"approved": True, "baseline": str(dst), "source": source_desc}

        return self.worker.submit(_do)

    def wait(self, payload: dict[str, Any]) -> dict[str, Any]:
        def _do() -> dict[str, Any]:
            cls = payload.get("window_cls") or payload.get("cls")
            title = payload.get("window_title") or payload.get("title")
            gone = bool(payload.get("gone", False))
            stable = bool(payload.get("stable", False))
            change = bool(payload.get("change", False))
            control_name = payload.get("control_name")
            text_target = payload.get("text")
            timeout_s = float(payload.get("timeout_s", 20.0))
            poll_s = float(payload.get("poll_s", 0.4))
            t0 = time.time()

            # Visual stability / visual change modes
            if stable or change:
                w = self._select_target_window(payload)
                _, _, prev_img = capture_window_image(w["hwnd"], crop_dwm=True)
                threshold = float(payload.get("threshold", 0.003))
                stable_for = float(payload.get("stable_duration_s", 0.8))
                stable_since: float | None = None
                while time.time() - t0 <= timeout_s:
                    time.sleep(poll_s)
                    _, _, cur_img = capture_window_image(w["hwnd"], crop_dwm=True)
                    ratio = compute_frame_diff_ratio(prev_img, cur_img)
                    if change:
                        if ratio >= threshold:
                            snap = self._inspect_sync(capture=bool(payload.get("capture", True)), annotate=True, include_raw_trees=False)
                            return {"changed": True, "diff_ratio": round(ratio, 5), **snap}
                    else:
                        if ratio <= threshold:
                            if stable_since is None:
                                stable_since = time.time()
                            if time.time() - stable_since >= stable_for:
                                snap = self._inspect_sync(capture=bool(payload.get("capture", True)), annotate=True, include_raw_trees=False)
                                return {"stable": True, "diff_ratio": round(ratio, 5), **snap}
                        else:
                            stable_since = None
                        prev_img = cur_img
                raise TimeoutError(f"Timeout ({timeout_s}s) aguardando {'mudanca' if change else 'estabilidade'} visual.")

            # Window/control/text wait loop
            matched = None
            while time.time() - t0 <= timeout_s:
                if not self._is_target_alive():
                    raise RuntimeError(f"Processo alvo encerrou durante wait (PID={self.root_pid}).")
                pids = self._active_pids()
                wins = enum_all_windows(pids=pids)
                crashes = detect_crashes_in_windows(wins, target_pids=pids)
                if crashes and not (cls and cls.lower() == "madexceptwndclass"):
                    return {"found": False, "crash_detected": True, "mad_except_detected": any(c["detector"] == "madexcept" for c in crashes), "crashes": crashes}

                matching_wins = [
                    w
                    for w in wins
                    if (not cls or cls.lower() in w["cls"].lower())
                    and (not title or title.lower() in w["title"].lower())
                ]

                if gone:
                    if not matching_wins:
                        return {"gone": True, "elapsed_s": round(time.time() - t0, 2)}
                    time.sleep(poll_s)
                    continue

                if control_name or text_target:
                    needle = norm_label(str(control_name or text_target))
                    for w in matching_wins:
                        els, _, _ = collect_elements(w["hwnd"], max_depth=4, max_nodes=120, include_text_labels=True)
                        if any(needle in norm_label(e.get("name", "")) or needle in norm_label(e.get("text", "")) for e in els):
                            matched = w
                            break
                    if matched:
                        break
                elif matching_wins:
                    matched = matching_wins[0]
                    break

                time.sleep(poll_s)

            if not matched:
                wins = enum_all_windows(pids=self._active_pids())
                raise TimeoutError(
                    f"Timeout ({timeout_s}s) aguardando cls={cls!r} title={title!r} control={control_name!r} text={text_target!r}. "
                    f"Abertas: {[(w['cls'], w['title']) for w in wins]}"
                )

            snap = self._inspect_sync(
                capture=bool(payload.get("capture", True)),
                annotate=bool(payload.get("annotate", True)),
                window_cls=cls,
                window_title=title,
                max_depth=4,
                max_nodes=100,
            )
            return {"found": True, "elapsed_s": round(time.time() - t0, 2), **snap}

        return self.worker.submit(_do)

    def assert_state(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("assert", payload)

        def _do() -> dict[str, Any]:
            res = evaluate_assertion(self, payload)
            det = res.get("details") or {}
            self._record_event(
                f"assert:{res['kind']}",
                res["message"],
                passed=bool(res["passed"]),
                screenshot=det.get("screenshot"),
                diff_png=det.get("diff_png"),
            )
            return res

        return self.worker.submit(_do)

    def crash_check(self) -> dict[str, Any]:
        return self.worker.submit(lambda: inspect_crashes(self._require_pids(), self.out_dir))

    def madexcept(self) -> dict[str, Any]:
        return self.worker.submit(lambda: inspect_madexcept(self._require_pids(), self.out_dir))

    def query(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_policy("query", payload)
        if not self.sandbox:
            raise RuntimeError("Nenhuma sandbox ativa.")
        sql = str(payload.get("sql", "")).strip()
        if not sql:
            raise ValueError("Parametro 'sql' vazio.")
        res = self.sandbox.run_query(sql)
        self._record_event("query", f"SQL rc={res.get('returncode')}: {sql[:90]}")
        return res

    def batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute a sequence of actions in one round-trip, skipping heavy intermediate captures."""
        steps = payload.get("steps")
        if not isinstance(steps, list) or not steps:
            raise InvalidArgumentError("Parametro 'steps' deve ser uma lista nao vazia de acoes.")
        stop_on_error = bool(payload.get("stop_on_error", True))
        capture_last = bool(payload.get("capture_last", True))
        fast_default = bool(payload.get("fast", False))

        dispatch: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "click": self.click,
            "type": self.type_text,
            "key": self.key,
            "hover": self.hover,
            "drag": self.drag,
            "scroll": self.scroll,
            "menu": self.menu,
            "window": self.window,
            "select": self.select_option,
            "checkbox": self.set_checkbox,
            "table": self.read_table,
            "file_dialog": self.file_dialog,
            "clipboard": self.clipboard,
            "wait": self.wait,
            "inspect": self.inspect,
            "assert": self.assert_state,
            "lint": self.lint,
            "perf": self.perf_summary,
            "query": self.query,
        }

        t_all = time.perf_counter()
        results: list[dict[str, Any]] = []
        passed = True
        for idx, raw_step in enumerate(steps):
            if not isinstance(raw_step, dict) or not raw_step.get("action"):
                raise InvalidArgumentError(f"Passo #{idx + 1} invalido: informe um objeto com campo 'action'.")
            step = dict(raw_step)
            act = str(step.pop("action")).strip().lower()
            t0 = time.perf_counter()
            try:
                if act == "sleep":
                    time.sleep(max(0.0, float(step.get("seconds", step.get("wait_s", 0.5)))))
                    r: dict[str, Any] = {"action": "sleep", "slept_s": float(step.get("seconds", step.get("wait_s", 0.5)))}
                elif act == "crash":
                    r = self.crash_check()
                elif act in dispatch:
                    if act in ("click", "type", "key", "hover", "drag", "scroll", "menu", "window", "select", "checkbox"):
                        step.setdefault("capture", False)
                        if fast_default:
                            step.setdefault("fast", True)
                            if act == "click":
                                step.setdefault("self_heal", False)
                                step.setdefault("wait_after", 0.25)
                            elif act == "type":
                                step.setdefault("wait_after", 0.1)
                            elif act == "key":
                                step.setdefault("wait_after", 0.2)
                    elif act == "inspect" and fast_default:
                        step.setdefault("fast", True)
                    r = dispatch[act](step)
                else:
                    raise InvalidArgumentError(f"Acao desconhecida em batch passo #{idx + 1}: {act!r}")

                step_ok = r.get("passed", True) if act == "assert" else True
                if not step_ok:
                    passed = False
                results.append(
                    {
                        "step": idx + 1,
                        "action": act,
                        "ok": bool(step_ok),
                        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                        "result": r,
                    }
                )
                if not step_ok and stop_on_error:
                    break
            except Exception as exc:  # noqa: BLE001
                passed = False
                results.append(
                    {
                        "step": idx + 1,
                        "action": act,
                        "ok": False,
                        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                        "error": str(exc),
                    }
                )
                if stop_on_error:
                    break

        final_state = None
        if capture_last and self._is_target_alive():
            try:
                final_state = self.inspect(
                    {
                        "capture": True,
                        "annotate": True,
                        "compact_only": True,
                        "include_raw_trees": False,
                        "fast": fast_default,
                    }
                )
            except Exception:  # noqa: BLE001
                final_state = None

        return {
            "passed": passed,
            "steps_executed": len(results),
            "total_steps": len(steps),
            "elapsed_ms": round((time.perf_counter() - t_all) * 1000.0, 1),
            "results": results,
            "state": final_state,
        }

    def live_frame(self, max_w: int = 1080, som: bool = False) -> bytes:
        now = time.time()
        key = f"{max_w}:{int(som)}"
        # Fast-path 1: fresh cached frame
        if self._last_frame_bytes and self._last_frame_key == key and (now - self._last_frame_ts) < 0.16:
            return self._last_frame_bytes
        # Fast-path 2: never clog STA queue while an action is executing — serve latest frame immediately!
        if self.worker.is_busy and self._last_frame_bytes:
            return self._last_frame_bytes

        # Non-blocking capture lock prevents concurrent PiP/browser clients from piling up
        acquired = self._frame_lock.acquire(blocking=False)
        if not acquired:
            return self._last_frame_bytes or capture_placeholder_frame("WinGuiAgent: capturando frame...")
        try:
            now = time.time()
            if self._last_frame_bytes and self._last_frame_key == key and (now - self._last_frame_ts) < 0.16:
                return self._last_frame_bytes
            if self.worker.is_busy and self._last_frame_bytes:
                return self._last_frame_bytes

            def _do() -> bytes:
                if not self._is_target_alive():
                    return capture_placeholder_frame("WinGuiAgent: aguardando inicio ou attach...")
                pids = self._active_pids()
                overlay = None
                if som and self._elements_cache:
                    overlay = [el for els in self._elements_cache.values() for el in els]
                jpg = capture_composite_frame(pids, max_w=max_w, last_click=self.last_click, overlay_elements=overlay)
                return jpg if jpg else capture_placeholder_frame(f"PID {self.root_pid} sem janela visivel...")

            frame = self.worker.submit(_do)
            self._last_frame_bytes = frame
            self._last_frame_key = key
            self._last_frame_ts = time.time()
            return frame
        finally:
            self._frame_lock.release()

    def events_snapshot(self) -> dict[str, Any]:
        return {
            "health": self.health(),
            "crash_detected": self.last_crash_detected,
            "mad_except_detected": self.last_mad_except,
            "last_click": self.last_click,
            "events": list(self.events),
        }

    def _cleanup_sync(self, kill_attached: bool = False) -> dict[str, Any]:
        video_info: dict[str, Any] | None = None
        if self.video_recorder is not None:
            video_info = self.video_recorder.stop_and_save("session.gif")
            self.video_recorder = None

        killed_pids: list[int] = []
        if self.root_pid is not None and (not self.attached or kill_attached):
            pids = get_process_tree_pids(self.root_pid)
            killed_pids = terminate_process_tree(pids)
            if self.proc is not None:
                try:
                    self.proc.wait(timeout=3)
                except Exception:  # noqa: BLE001
                    pass
            elif killed_pids:
                time.sleep(0.35)

        if self.job_object is not None:
            try:
                self.job_object.close()
            except Exception:  # noqa: BLE001
                pass
            self.job_object = None

        sb_res: dict[str, Any] = {"kind": "none", "tmp_dir_exists": False, "reg_key_exists": False}
        if self.sandbox:
            sb_res = self.sandbox.cleanup()

        desktop_closed = False
        if self.isolated_desktop is not None:
            desktop_closed = self.isolated_desktop.close()
            self.isolated_desktop = None

        res = {
            "detached": bool(self.attached and not kill_attached),
            "killed_pid": self.root_pid if killed_pids else None,
            "killed_pids": killed_pids,
            "isolated_desktop_closed": desktop_closed,
            "session_gif": video_info.get("gif_path") if video_info else None,
            "session_mp4": video_info.get("mp4_path") if video_info else None,
            "perf": self.perf.summary(),
            **sb_res,
        }
        self.proc = None
        self.root_pid = None
        self.attached = False
        self.sandbox = None
        self._elements_cache.clear()
        self._prev_elements_cache.clear()
        return res

    def stop(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        self._check_policy("stop", payload)

        def _do() -> dict[str, Any]:
            self._record_event("stop", "Sessao encerrada e recursos limpos")
            res = self._cleanup_sync(kill_attached=bool(payload.get("kill_attached", False)))
            replay = generate_replay_html(self.out_dir, self.events)
            res["replay_html"] = str(replay)
            return res

        if self.worker.closed:
            return {"already_closed": True}
        return self.worker.submit(_do)

    def close(self, kill_attached: bool = False) -> dict[str, Any]:
        """Clean up active target/sandbox AND deterministically shut down the STA worker thread."""
        if self._closed:
            return {"closed": True}
        self._closed = True
        res: dict[str, Any] = {}
        try:
            if not self.worker.closed and self.worker.is_alive():
                res = self.worker.submit(lambda: self._cleanup_sync(kill_attached=kill_attached))
            else:
                res = self._cleanup_sync(kill_attached=kill_attached)
        finally:
            self.worker.close()
        res["worker_closed"] = True
        return res

    def __enter__(self) -> "GuiSessionController":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


class SessionManager:
    """Manages multiple concurrent named GUI sessions (default='default') inside one daemon or MCP server."""

    def __init__(
        self,
        base_out_dir: str | pathlib.Path,
        max_sessions: int = 16,
        policy: SecurityPolicy | None = None,
    ) -> None:
        self.base_out_dir = pathlib.Path(base_out_dir).resolve()
        self.base_out_dir.mkdir(parents=True, exist_ok=True)
        self.max_sessions = max(1, int(max_sessions))
        self.policy: SecurityPolicy = policy or SecurityPolicy()
        self._lock = threading.Lock()
        self.sessions: dict[str, Any] = {
            "default": GuiSessionController(self.base_out_dir, policy=self.policy)
        }

    def _session_dir(self, key: str) -> pathlib.Path:
        if key == "default":
            return self.base_out_dir
        safe = _safe_name(key)
        if safe != key:
            safe = f"{safe}_{hashlib.sha256(key.encode('utf-8')).hexdigest()[:6]}"
        return self.base_out_dir / f"session_{safe}"

    def attach_remote_session(
        self,
        name: str,
        remote_url: str,
        *,
        auth_token: str = "",
        remote_session: str = "default",
        sandbox_provider: Any = None,
    ) -> Any:
        """Bind a named session to a remote WinGuiAgent HTTP daemon (Windows Sandbox / VM / LAN)."""
        from win_gui_agent.remote_session import RemoteSessionController

        key = (name or "default").strip() or "default"
        old = None
        with self._lock:
            if key not in self.sessions and len(self.sessions) >= self.max_sessions:
                raise SessionLimitError(
                    f"Limite maximo de sessoes simultaneas ({self.max_sessions}) atingido. Encerre uma sessao antes de abrir outra.",
                    details={"max_sessions": self.max_sessions},
                )
            old = self.sessions.get(key)
            sub = self._session_dir(key)
            ctrl = RemoteSessionController(
                remote_url,
                out_dir=sub,
                auth_token=auth_token,
                remote_session=remote_session,
                sandbox_provider=sandbox_provider,
            )
            self.sessions[key] = ctrl
        if old is not None:
            try:
                old.close()
            except Exception:  # noqa: BLE001
                pass
        return ctrl

    def prepare_windows_sandbox_session(self, name: str, payload: dict[str, Any]) -> Any:
        """Launch a fresh Windows Sandbox (.wsb) with WinGuiAgent daemon and bind a RemoteSessionController."""
        from win_gui_agent.config import WindowsSandboxConfig
        from win_gui_agent.sandboxes.windows_sandbox import WindowsSandboxProvider

        cfg = WindowsSandboxConfig(
            vgpu=str(payload.get("wsb_vgpu") or payload.get("vgpu") or "Default"),
            networking=str(payload.get("wsb_networking") or "Enable"),
            memory_mb=int(payload.get("wsb_memory_mb") or payload.get("memory_mb") or 4096),
            clipboard_redirection=str(payload.get("wsb_clipboard") or "Disable"),
            port=int(payload.get("wsb_port") or 18765),
            wait_ready_s=float(payload.get("wsb_wait_ready_s") or payload.get("wait_ready_s") or 90.0),
            python_host_dir=str(payload.get("wsb_python_dir") or ""),
            sandbox_app_exe=str(payload.get("sandbox_app_exe") or ""),
        )
        provider = WindowsSandboxProvider(cfg, exe_path=str(payload.get("exe_path") or ""))
        provider.prepare(launch=True, wait_ready=True)
        return self.attach_remote_session(
            name,
            provider.remote_url,
            auth_token=provider.auth_token,
            remote_session="default",
            sandbox_provider=provider,
        )

    def has(self, name: str | None) -> bool:
        key = (name or "default").strip() or "default"
        with self._lock:
            return key in self.sessions

    def get(self, name: str | None = None, create: bool = True) -> GuiSessionController:
        key = (name or "default").strip() or "default"
        with self._lock:
            if key in self.sessions:
                return self.sessions[key]
            if not create:
                raise SessionNotFoundError(f"Sessao nao encontrada: {key!r}", details={"session": key})
            if len(self.sessions) >= self.max_sessions:
                raise SessionLimitError(
                    f"Limite maximo de sessoes simultaneas ({self.max_sessions}) atingido. Encerre uma sessao antes de abrir outra.",
                    details={"max_sessions": self.max_sessions},
                )
            sub = self._session_dir(key)
            self.sessions[key] = GuiSessionController(sub, policy=self.policy)
            return self.sessions[key]

    def close_session(self, name: str, kill_attached: bool = False) -> dict[str, Any]:
        key = (name or "default").strip() or "default"
        with self._lock:
            ctrl = self.sessions.get(key)
            if ctrl is None:
                raise SessionNotFoundError(f"Sessao nao encontrada: {key!r}", details={"session": key})
            if key != "default":
                del self.sessions[key]
        if key == "default":
            return ctrl.stop({"kill_attached": kill_attached})
        return ctrl.close(kill_attached=kill_attached)

    def list_sessions(self) -> dict[str, Any]:
        with self._lock:
            items = {k: ctrl.health() for k, ctrl in self.sessions.items()}
        return {"count": len(items), "sessions": items}

    def diff_sessions(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Visually compare the active windows of two concurrent named sessions side-by-side."""
        sa = str(payload.get("session_a") or "default")
        sb = str(payload.get("session_b") or "")
        if not sb:
            raise ValueError("Parametro 'session_b' e obrigatorio para diff_sessions.")
        ctrl_a = self.get(sa)
        ctrl_b = self.get(sb)

        def _cap(ctrl: GuiSessionController, cls: str | None, title: str | None):
            def _inner():
                w = ctrl._select_target_window({"window_cls": cls, "window_title": title})
                _, _, img = capture_window_image(w["hwnd"], crop_dwm=True)
                return w, img

            return ctrl.worker.submit(_inner)

        wa, img_a = _cap(ctrl_a, payload.get("window_cls_a") or payload.get("window_cls"), payload.get("window_title_a"))
        wb, img_b = _cap(ctrl_b, payload.get("window_cls_b") or payload.get("window_cls"), payload.get("window_title_b"))
        out_p = pathlib.Path(payload["out_path"]) if payload.get("out_path") else (
            self.base_out_dir / f"diff_{_safe_name(sa)}_vs_{_safe_name(sb)}_{int(time.time())}.png"
        )
        res = compare_images(
            baseline=img_a,
            current=img_b,
            max_diff_ratio=float(payload.get("max_diff_ratio", 0.01)),
            channel_tolerance=int(payload.get("channel_tolerance", 8)),
            max_shift_px=int(payload.get("max_shift_px", 1)),
            min_ssim=float(payload["min_ssim"]) if payload.get("min_ssim") is not None else None,
            ignore_rects=payload.get("ignore_rects"),
            diff_out_path=out_p,
        )
        return {"session_a": sa, "session_b": sb, "window_a": wa, "window_b": wb, **res}

    def prune(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        self.policy.check_action("prune", payload)
        with self._lock:
            active_dirs = {
                str(sb.tmp_dir)
                for c in self.sessions.values()
                for sb in (getattr(c, "sandbox", None) or getattr(c, "sandbox_provider", None),)
                if sb is not None and getattr(sb, "tmp_dir", None)
            }
        return prune_orphans(
            roots=payload.get("roots"),
            max_age_hours=float(payload.get("max_age_hours", 2.0)),
            active_dirs=active_dirs,
            reg_base_keys=payload.get("reg_base_keys"),
            dry_run=bool(payload.get("dry_run", False)),
        )

    def cleanup_all(self, close_workers: bool = False) -> None:
        with self._lock:
            ctrls = list(self.sessions.values())
            if close_workers:
                self.sessions.clear()
        for c in ctrls:
            try:
                if close_workers or not hasattr(c, "_cleanup_sync"):
                    c.close()
                else:
                    c._cleanup_sync()
            except Exception:  # noqa: BLE001
                pass


# Re-exported modular HTTP server (Issue #4 — 100% backward compatible)
from win_gui_agent.http_server import _ReuseThreadingHTTPServer, create_http_server, serve  # noqa: E402,F401
