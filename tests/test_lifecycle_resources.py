# -*- coding: utf-8 -*-
"""Tests for Issue #3: STA worker thread shutdown, SessionManager limits, WindowsJobObject, WinError reporting, worker timeouts."""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from win_gui_agent import capture_wgc, vision
from win_gui_agent.daemon import GuiSessionController, SessionManager
from win_gui_agent.desktop import IsolatedDesktop, WindowsJobObject
from win_gui_agent.win32_backend import is_pid_alive


class _BlockingStream:
    def readline(self) -> str:
        time.sleep(2.0)
        return ""


class ResourceLifecycleTests(unittest.TestCase):
    def test_sta_worker_threads_do_not_leak_across_sessions(self) -> None:
        base_threads = threading.active_count()
        with tempfile.TemporaryDirectory() as td:
            for i in range(6):
                with GuiSessionController(out_dir=pathlib.Path(td) / f"s{i}") as ctrl:
                    self.assertTrue(ctrl.health()["ok"])
                self.assertTrue(ctrl.worker.closed)
                with self.assertRaises(RuntimeError):
                    ctrl.worker.submit(lambda: 1)
        time.sleep(0.15)
        self.assertLessEqual(threading.active_count(), base_threads + 1)

    def test_session_manager_limits_non_creating_get_and_close_session(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mgr = SessionManager(base_out_dir=td, max_sessions=3)
            try:
                self.assertTrue(mgr.has("default"))
                self.assertFalse(mgr.has("ghost"))
                with self.assertRaises(KeyError):
                    mgr.get("ghost", create=False)

                c1 = mgr.get("a/b")
                c2 = mgr.get("a_b")
                self.assertNotEqual(c1.out_dir, c2.out_dir)

                with self.assertRaises(RuntimeError):
                    mgr.get("fourth_exceeds_limit")

                res = mgr.close_session("a/b")
                self.assertTrue(res["worker_closed"])
                self.assertFalse(mgr.has("a/b"))
                self.assertTrue(c1.worker.closed)
            finally:
                mgr.cleanup_all(close_workers=True)

    def test_windows_job_object_kills_assigned_process_on_close(self) -> None:
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            job = WindowsJobObject()
            assigned = job.assign_pid(proc.pid)
            self.assertTrue(assigned)
            self.assertTrue(is_pid_alive(proc.pid))
            job.close()
            proc.wait(timeout=4)
            self.assertFalse(is_pid_alive(proc.pid))
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=3)

    def test_isolated_desktop_reports_real_nonzero_winerror(self) -> None:
        # Backslash in desktop name is invalid for CreateDesktopW -> WinError != 0
        desk = IsolatedDesktop(name="bad\\desktop\\name")
        with self.assertRaises(OSError) as ctx:
            desk.create()
        self.assertNotIn("WinError=0", str(ctx.exception))

    def test_worker_readline_timeout_raises_cleanly(self) -> None:
        with self.assertRaises(TimeoutError):
            vision._readline_with_timeout(_BlockingStream(), timeout_s=0.15)
        with self.assertRaises(TimeoutError):
            capture_wgc._readline_with_timeout(_BlockingStream(), timeout_s=0.15)


if __name__ == "__main__":
    unittest.main()
