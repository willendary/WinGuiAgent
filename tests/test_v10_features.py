# -*- coding: utf-8 -*-
"""Comprehensive tests for WinGuiAgent v1.0.0 features:
- Diagnostics (UAC/UIPI elevation detection, RAM/GDI/USER/CPU telemetry, PerfTracker & perf_budget)
- Extra Sandboxes (SqliteSandbox, ConfigBackupSandbox file + HKCU registry restore, prune_orphans)
- Reporting (JUnit XML exporter) & Video (build_gif_from_shots + continuous SessionVideoRecorder)
- Genuine occluded Direct3D11 WGC capture (wgc_d3d11)
- Playwright-style Auto-Wait (delayed button appearing asynchronously)
- Responsive Multi-Viewport Audit & Accessibility/Tab-Order Audit
- Approve Baseline & Multi-Session SessionManager + diff_sessions
- Automated A/B Build Comparator (compare_builds pass & regression detection)
- Pytest plugin (GuiTestClient & GuiTestCase)
"""
from __future__ import annotations

import ctypes
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import winreg
import xml.etree.ElementTree as ET

from PIL import Image

from win_gui_agent import capture_wgc, win32_backend
from win_gui_agent.compare_builds import compare_builds
from win_gui_agent.config import ConfigBackupConfig, SqliteSandboxConfig
from win_gui_agent.daemon import GuiSessionController, SessionManager
from win_gui_agent.diagnostics import (
    PerfTracker,
    check_uipi_mismatch,
    is_process_elevated,
    sample_process_metrics,
)
from win_gui_agent.pytest_plugin import GuiTestCase, GuiTestClient
from win_gui_agent.reporting import write_junit_xml
from win_gui_agent.sandboxes.extra import ConfigBackupSandbox, SqliteSandbox, prune_orphans
from win_gui_agent.video import build_gif_from_shots


# Self-contained pure-Win32 test GUI app supporting:
# - optional --delay-ms N (creates "DelayedReady" button after N ms via WM_TIMER)
# - optional --variant B (changes status text and background color to trigger A/B diff)
# - optional --title T
_WIN32_V10_FIXTURE = textwrap.dedent(
    r"""
    import ctypes
    from ctypes import wintypes as wt
    import sys

    delay_ms = 0
    variant = "A"
    title = "WgaV10Fixture"
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == "--delay-ms" and i + 1 < len(args):
            delay_ms = int(args[i + 1])
        elif a == "--variant" and i + 1 < len(args):
            variant = args[i + 1]
        elif a == "--title" and i + 1 < len(args):
            title = args[i + 1]

    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    g32 = ctypes.windll.gdi32

    WS_OVERLAPPEDWINDOW = 0x00CF0000
    WS_VISIBLE = 0x10000000
    WS_CHILD = 0x40000000
    WS_TABSTOP = 0x00010000
    WS_BORDER = 0x00800000
    BS_PUSHBUTTON = 0x00000000
    BS_AUTOCHECKBOX = 0x00000003
    WM_CREATE = 0x0001
    WM_DESTROY = 0x0002
    WM_COMMAND = 0x0111
    WM_TIMER = 0x0113
    TIMER_DELAY_BTN = 101
    ID_EDIT = 1001
    ID_CHK = 1002
    ID_BTN_ACTION = 1003
    ID_BTN_DELAYED = 1004
    ID_STATUS = 1005

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wt.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wt.HINSTANCE),
            ("hIcon", wt.HANDLE),
            ("hCursor", wt.HANDLE),
            ("hbrBackground", wt.HANDLE),
            ("lpszMenuName", wt.LPCWSTR),
            ("lpszClassName", wt.LPCWSTR),
        ]

    u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u32.DefWindowProcW.restype = ctypes.c_ssize_t
    u32.CreateWindowExW.restype = wt.HWND
    u32.SetWindowTextW.argtypes = [wt.HWND, wt.LPCWSTR]

    state = {"status_hwnd": 0, "delayed_hwnd": 0}
    hinst = k32.GetModuleHandleW(None)
    bg_color = 0x00F5F0E8 if variant == "A" else 0x002222AA
    bg_brush = g32.CreateSolidBrush(bg_color)

    def wnd_proc(hwnd, msg, wp, lp):
        if msg == WM_CREATE:
            u32.CreateWindowExW(
                0, "EDIT", "Inicial" if variant == "A" else "VarianteB",
                WS_CHILD | WS_VISIBLE | WS_BORDER | WS_TABSTOP,
                20, 20, 220, 28, hwnd, ID_EDIT, hinst, None
            )
            u32.CreateWindowExW(
                0, "BUTTON", "Aceitar",
                WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_AUTOCHECKBOX,
                20, 62, 160, 24, hwnd, ID_CHK, hinst, None
            )
            u32.CreateWindowExW(
                0, "BUTTON", "Executar" if variant == "A" else "ConfirmarV2",
                WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
                20, 100, 130, 32, hwnd, ID_BTN_ACTION, hinst, None
            )
            state["status_hwnd"] = u32.CreateWindowExW(
                0, "STATIC", "Pronto A" if variant == "A" else "MODO NOVO V2",
                WS_CHILD | WS_VISIBLE,
                20, 150, 280, 28, hwnd, ID_STATUS, hinst, None
            )
            if delay_ms > 0:
                u32.SetTimer(hwnd, TIMER_DELAY_BTN, delay_ms, None)
            return 0
        elif msg == WM_TIMER and wp == TIMER_DELAY_BTN:
            u32.KillTimer(hwnd, TIMER_DELAY_BTN)
            if not state["delayed_hwnd"]:
                state["delayed_hwnd"] = u32.CreateWindowExW(
                    0, "BUTTON", "DelayedReady",
                    WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
                    170, 100, 130, 32, hwnd, ID_BTN_DELAYED, hinst, None
                )
            return 0
        elif msg == WM_COMMAND:
            cid = wp & 0xFFFF
            if cid == ID_BTN_ACTION:
                u32.SetWindowTextW(state["status_hwnd"], "ACTION_OK" if variant == "A" else "ACTION_V2_DIFF")
            elif cid == ID_BTN_DELAYED:
                u32.SetWindowTextW(state["status_hwnd"], "READY_CLICKED")
            return 0
        elif msg == WM_DESTROY:
            u32.PostQuitMessage(0)
            return 0
        return u32.DefWindowProcW(hwnd, msg, wp, lp)

    proc = WNDPROC(wnd_proc)
    cls_name = f"WgaV10Win_{variant}"
    wc = WNDCLASSW()
    wc.lpfnWndProc = proc
    wc.hInstance = hinst
    wc.hbrBackground = bg_brush
    wc.lpszClassName = cls_name
    u32.RegisterClassW(ctypes.byref(wc))

    hwnd = u32.CreateWindowExW(
        0, cls_name, title,
        WS_OVERLAPPEDWINDOW | WS_VISIBLE,
        120, 100, 420, 280,
        None, None, hinst, None
    )
    u32.ShowWindow(hwnd, 5)
    u32.UpdateWindow(hwnd)

    msg = wt.MSG()
    while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if not u32.IsDialogMessageW(hwnd, ctypes.byref(msg)):
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))
    """
)


def _write_fixture_script(base_dir: pathlib.Path) -> pathlib.Path:
    p = base_dir / "v10_fixture.py"
    p.write_text(_WIN32_V10_FIXTURE, encoding="utf-8")
    return p


class V10UnitFeaturesTests(unittest.TestCase):
    def test_diagnostics_elevation_uipi_and_perf_tracker(self) -> None:
        elevated, err = is_process_elevated()
        self.assertIsInstance(elevated, bool)
        self.assertEqual(err, 0)

        uipi = check_uipi_mismatch(os.getpid())
        self.assertFalse(uipi["uipi_blocked"])
        self.assertEqual(uipi["self_elevated"], uipi["target_elevated"])

        m = sample_process_metrics({os.getpid()})
        self.assertGreater(m["working_set_mb"], 0.0)
        self.assertGreaterEqual(m["gdi_handles"], 0)
        self.assertGreaterEqual(m["user_handles"], 0)
        self.assertGreater(m["kernel_handles"], 0)
        self.assertGreaterEqual(m["cpu_time_s"], 0.0)

        tracker = PerfTracker()
        tracker.record("start", {os.getpid()}, latency_ms=12.5)
        tracker.record("click", {os.getpid()}, latency_ms=25.5)
        s = tracker.summary()
        self.assertEqual(s["sample_count"], 2)
        self.assertGreater(s["peak_ram_mb"], 0.0)
        self.assertAlmostEqual(s["avg_latency_ms"], 19.0, places=1)

        ok = tracker.evaluate_budget({"max_ram_mb": 65536, "max_latency_ms": 5000})
        self.assertTrue(ok["passed"])
        fail = tracker.evaluate_budget({"max_ram_mb": 0.001, "max_latency_ms": 1.0})
        self.assertFalse(fail["passed"])
        self.assertGreaterEqual(len(fail["violations"]), 2)

    def test_sqlite_sandbox_clone_query_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src_dir = pathlib.Path(td) / "source_db"
            sandbox_root = pathlib.Path(td) / "sandboxes"
            src_dir.mkdir()
            sandbox_root.mkdir()
            src_db = src_dir / "app.db"
            conn = sqlite3.connect(str(src_db))
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
            conn.executemany("INSERT INTO items (name) VALUES (?)", [("A",), ("B",)])
            conn.commit()
            conn.close()

            sb = SqliteSandbox(SqliteSandboxConfig(source_db=str(src_db), temp_root=str(sandbox_root)))
            info = sb.prepare()
            try:
                clone_db = pathlib.Path(info["tmp_db"])
                self.assertTrue(clone_db.is_file())
                self.assertNotEqual(clone_db.resolve(), src_db.resolve())
                self.assertEqual(sb.launch_env()["WINGUI_SQLITE_DB"], str(clone_db))

                ins = sb.run_query("INSERT INTO items (name) VALUES ('C')")
                self.assertEqual(ins["returncode"], 0)
                sel = sb.run_query("SELECT COUNT(*) AS cnt FROM items")
                self.assertEqual(sel["returncode"], 0)
                self.assertEqual(sel["columns"], ["cnt"])
                self.assertEqual(sel["rows"][0][0], 3)
            finally:
                sb.cleanup()

            self.assertFalse(clone_db.exists())
            # Original database must remain completely untouched
            conn = sqlite3.connect(str(src_db))
            cnt = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
            conn.close()
            self.assertEqual(cnt, 2)

    def test_config_backup_sandbox_file_and_hkcu_registry_restore(self) -> None:
        reg_subkey = rf"Software\WinGuiAgentUnitTest_{os.getpid()}_{int(time.time())}"
        with tempfile.TemporaryDirectory() as td:
            cfg_file = pathlib.Path(td) / "settings.ini"
            cfg_file.write_text("[App]\ntheme=light\n", encoding="utf-8")

            # Seed temporary HKCU tree with value + subkey
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, reg_subkey, 0, winreg.KEY_WRITE) as k:
                winreg.SetValueEx(k, "Theme", 0, winreg.REG_SZ, "Light")
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, reg_subkey + r"\Sub", 0, winreg.KEY_WRITE) as sk:
                winreg.SetValueEx(sk, "Count", 0, winreg.REG_DWORD, 42)

            try:
                sb = ConfigBackupSandbox(
                    ConfigBackupConfig(files=[str(cfg_file)], reg_keys=[reg_subkey], temp_root=td)
                )
                sb.prepare()

                # Mutate file and registry during test
                cfg_file.write_text("[App]\ntheme=corrupted\n", encoding="utf-8")
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_subkey, 0, winreg.KEY_WRITE) as k:
                    winreg.SetValueEx(k, "Theme", 0, winreg.REG_SZ, "Dark")
                    winreg.SetValueEx(k, "Injected", 0, winreg.REG_SZ, "Junk")
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, reg_subkey + r"\Sub")

                sb.cleanup()

                # Verify atomic restoration of both file and registry
                self.assertEqual(cfg_file.read_text(encoding="utf-8"), "[App]\ntheme=light\n")
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_subkey, 0, winreg.KEY_READ) as k:
                    val, _ = winreg.QueryValueEx(k, "Theme")
                    self.assertEqual(val, "Light")
                    with self.assertRaises(FileNotFoundError):
                        winreg.QueryValueEx(k, "Injected")
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_subkey + r"\Sub", 0, winreg.KEY_READ) as sk:
                    cnt, _ = winreg.QueryValueEx(sk, "Count")
                    self.assertEqual(cnt, 42)
            finally:
                # Delete test HKCU key cleanly
                for sub in (reg_subkey + r"\Sub", reg_subkey):
                    try:
                        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                    except OSError:
                        pass

    def test_prune_orphans_removes_old_and_preserves_active(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            old_dir = root / "gui_agent_old_orphan"
            active_dir = root / "gui_agent_active_session"
            fresh_dir = root / "gui_agent_fresh_session"
            for d in (old_dir, active_dir, fresh_dir):
                d.mkdir()
                (d / "dummy.txt").write_text("x", encoding="utf-8")

            old_ts = time.time() - (48 * 3600)
            os.utime(old_dir, (old_ts, old_ts))
            os.utime(active_dir, (old_ts, old_ts))

            dry = prune_orphans(roots=[root], max_age_hours=24.0, active_dirs={str(active_dir)}, dry_run=True)
            self.assertIn(str(old_dir), dry["removed_dirs"])
            self.assertTrue(old_dir.exists())

            real = prune_orphans(roots=[root], max_age_hours=24.0, active_dirs={str(active_dir)}, dry_run=False)
            self.assertIn(str(old_dir), real["removed_dirs"])
            self.assertFalse(old_dir.exists())
            self.assertTrue(active_dir.exists())
            self.assertTrue(fresh_dir.exists())

    def test_junit_xml_exporter_and_gif_builder(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td)
            report = {
                "name": "suite_v10",
                "duration_s": 1.25,
                "steps": [
                    {"step": 1, "label": "open", "action": "start", "passed": True, "duration_s": 0.4},
                    {"step": 2, "label": "check_ui", "action": "assert", "passed": False, "duration_s": 0.5, "result": {"message": "Mismatch"}},
                    {"step": 3, "label": "boom", "action": "click", "passed": False, "duration_s": 0.35, "error": "Timeout"},
                ],
            }
            junit_p = write_junit_xml(report, out / "junit.xml")
            tree = ET.parse(junit_p)
            root_el = tree.getroot()
            self.assertEqual(root_el.tag, "testsuites")
            suite = root_el.find("testsuite")
            self.assertIsNotNone(suite)
            assert suite is not None
            self.assertEqual(suite.attrib["tests"], "3")
            self.assertEqual(suite.attrib["failures"], "1")
            self.assertEqual(suite.attrib["errors"], "1")

            shots = []
            for idx, col in enumerate(((200, 40, 40), (40, 200, 40), (40, 40, 200))):
                p = out / f"f{idx}.png"
                Image.new("RGB", (120, 80), col).save(p)
                shots.append(p)
            gif_path = build_gif_from_shots(shots, out / "session.gif", frame_ms=200)
            self.assertIsNotNone(gif_path)
            assert gif_path is not None
            self.assertTrue(gif_path.read_bytes().startswith(b"GIF8"))
            with Image.open(gif_path) as im:
                self.assertEqual(getattr(im, "n_frames", 1), 3)


class V10LiveGuiFeaturesTests(unittest.TestCase):
    def test_true_wgc_d3d11_occluded_capture_live(self) -> None:
        code = textwrap.dedent(
            """
            import ctypes, tkinter as tk
            r = tk.Tk()
            r.title("WGCBlueTarget")
            r.geometry("300x180+110+110")
            tk.Label(r, text="WGC", bg="#0033cc", fg="white").pack(fill="both", expand=True)
            cover = tk.Toplevel(r)
            cover.title("WGCRedOccluder")
            cover.geometry("420x280+70+70")
            tk.Label(cover, text="COVER", bg="#cc0000", fg="white").pack(fill="both", expand=True)
            cover.attributes("-topmost", True)
            r.update()
            cover.update()
            hwnd = ctypes.windll.user32.GetParent(r.winfo_id()) or r.winfo_id()
            print(hwnd, flush=True)
            r.after(10000, r.destroy)
            r.mainloop()
            """
        )
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            assert p.stdout is not None
            hwnd = int(p.stdout.readline().strip())
            time.sleep(0.2)
            rect = win32_backend.get_visual_rect(hwnd)
            method, img = capture_wgc.capture_window_gpu(hwnd, rect)
            self.assertIsNotNone(img)
            assert img is not None
            if capture_wgc._GPU_WORKER.true_wgc_available:
                self.assertEqual(method, "wgc_d3d11")
                px = img.getpixel((25, img.height - 25))
                # Must see blue target behind topmost red occluder
                self.assertGreater(px[2], 150)
                self.assertLess(px[0], 50)
        finally:
            capture_wgc.shutdown_gpu_worker()
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:  # noqa: BLE001
                pass
            if p.stdout:
                p.stdout.close()

    def test_live_autowait_audits_perf_baseline_and_video(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td)
            fixture = _write_fixture_script(out)
            ctrl = GuiSessionController(out_dir=out / "run")
            try:
                started = ctrl.start(
                    {
                        "exe_path": sys.executable,
                        "args": [str(fixture), "--delay-ms", "650"],
                        "wait_s": 0.4,
                        "auto_wait_s": 4.0,
                        "record_video": True,
                        "video_fps": 4.0,
                        "capture": True,
                    }
                )
                self.assertFalse(started["uipi"]["uipi_blocked"])
                self.assertGreater(started["perf"]["working_set_mb"], 0.0)

                # DelayedReady does not exist yet at t=0.4s; Auto-Wait must wait for it and click it!
                clicked = ctrl.click({"name": "DelayedReady", "capture": True, "wait_after": 0.2})
                self.assertGreater(clicked["detail"].get("auto_waited_s", 0.0), 0.1)

                # Confirm status label changed to READY_CLICKED
                check_txt = ctrl.assert_state({"kind": "text_visible", "text": "READY_CLICKED"})
                self.assertTrue(check_txt["passed"])

                # Responsive multi-viewport audit + original geometry restore
                resp = ctrl.responsive_audit({"viewports": [[380, 260], [500, 340]], "use_ocr": False})
                self.assertEqual(resp["viewports_tested"], 2)
                self.assertEqual(len(resp["results"]), 2)

                # Accessibility / Tab-order audit
                a11y = ctrl.a11y_audit({"check_tab_order": True, "max_tabs": 6})
                self.assertGreater(a11y["interactive_count"], 0)
                self.assertIn("unique_tab_stops", a11y)

                # Perf budget assertion
                perf_ok = ctrl.assert_state({"kind": "perf_budget", "max_ram_mb": 4096, "max_gdi_handles": 2000})
                self.assertTrue(perf_ok["passed"])

                # Approve baseline from live window
                base_png = out / "baselines" / "home.png"
                appr = ctrl.approve_baseline({"baseline": str(base_png)})
                self.assertTrue(appr["approved"])
                self.assertTrue(base_png.is_file())

                stopped = ctrl.stop({})
                self.assertTrue(pathlib.Path(stopped["replay_html"]).is_file())
                gif_p = stopped.get("session_gif")
                self.assertTrue(gif_p and pathlib.Path(gif_p).is_file())
                self.assertTrue(pathlib.Path(gif_p).read_bytes().startswith(b"GIF8"))
            finally:
                if ctrl.root_pid is not None:
                    ctrl.stop({})

    def test_multi_session_manager_and_diff_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td)
            fixture = _write_fixture_script(out)
            mgr = SessionManager(base_out_dir=out / "multi")
            try:
                mgr.get("v1").start({"exe_path": sys.executable, "args": [str(fixture), "--title", "AppSess1"], "wait_s": 0.6})
                mgr.get("v2").start({"exe_path": sys.executable, "args": [str(fixture), "--title", "AppSess2"], "wait_s": 0.6})
                listed = mgr.list_sessions()
                self.assertIn("v1", listed["sessions"])
                self.assertIn("v2", listed["sessions"])

                diff = mgr.diff_sessions({"session_a": "v1", "session_b": "v2", "min_ssim": 0.85, "max_diff_ratio": 0.15})
                self.assertTrue(diff["passed"])
                self.assertTrue(pathlib.Path(diff["diff_png"]).is_file())
            finally:
                mgr.cleanup_all()

    def test_compare_builds_ab_pass_and_regression(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td)
            fixture = _write_fixture_script(out)

            # Create tiny .bat wrappers for Build Old (variant A), Build Same (variant A), and Build New (variant B)
            bat_old = out / "build_old.bat"
            bat_same = out / "build_same.bat"
            bat_new = out / "build_new.bat"
            bat_old.write_text(f'@"{sys.executable}" "{fixture}" --variant A --title "BuildApp"\n', encoding="utf-8")
            bat_same.write_text(f'@"{sys.executable}" "{fixture}" --variant A --title "BuildApp"\n', encoding="utf-8")
            bat_new.write_text(f'@"{sys.executable}" "{fixture}" --variant B --title "BuildApp"\n', encoding="utf-8")

            scenario = {
                "name": "ab_smoke",
                "steps": [
                    {"label": "Launch", "action": "start", "exe_path": "${APP_EXE}", "wait_s": 0.9, "capture": True},
                    {"label": "Inspect", "action": "inspect", "capture": True, "annotate": False},
                ],
            }

            # 1) Identical builds -> PASS
            rep_pass = compare_builds(
                old_exe=str(bat_old),
                new_exe=str(bat_same),
                scenario=scenario,
                out_dir=out / "ab_pass",
                max_diff_ratio=0.02,
                min_ssim=0.95,
                junit_path=out / "ab_pass" / "junit.xml",
            )
            self.assertTrue(rep_pass["passed"])
            self.assertTrue(pathlib.Path(rep_pass["compare_html"]).is_file())
            self.assertTrue((out / "ab_pass" / "junit.xml").is_file())

            # 2) Modified build (different background + text) -> REGRESSION DETECTED
            rep_fail = compare_builds(
                old_exe=str(bat_old),
                new_exe=str(bat_new),
                scenario=scenario,
                out_dir=out / "ab_fail",
                max_diff_ratio=0.02,
                min_ssim=0.95,
            )
            self.assertFalse(rep_fail["passed"])
            self.assertGreaterEqual(rep_fail["regressions_found"], 1)

    def test_pytest_plugin_client(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td)
            fixture = _write_fixture_script(out)
            client = GuiTestClient(out_dir=out / "pt")
            try:
                client.start(exe_path=sys.executable, args=[str(fixture)], wait_s=0.6)
                snap = client.inspect(capture=True)
                self.assertGreaterEqual(snap["window_count"], 1)
                self.assertGreater(len(snap["windows"][0]["elements"]), 0)
                client.assert_no_crash()
                client.assert_perf(max_ram_mb=4096)
            finally:
                client.stop()
        # Sanity check GuiTestCase class exists and is a unittest.TestCase subclass
        self.assertTrue(issubclass(GuiTestCase, unittest.TestCase))


if __name__ == "__main__":
    unittest.main()
