# -*- coding: utf-8 -*-
"""Tests for Issue #6: PID-scoped WerFault detection, hung window detection, NTSTATUS decoding & pluggable crash detectors."""
from __future__ import annotations

import subprocess
import sys
import textwrap
import time
import unittest
from unittest.mock import patch

from win_gui_agent.crash import (
    decode_exit_code,
    detect_crashes_in_windows,
    detect_hung_windows,
    register_crash_detector,
    unregister_crash_detector,
)


class CrashAndHangDetectorTests(unittest.TestCase):
    def test_ntstatus_exit_code_decoding(self) -> None:
        av = decode_exit_code(-1073741819)  # signed 0xC0000005
        self.assertEqual(av["name"], "STATUS_ACCESS_VIOLATION")
        self.assertEqual(av["hex"], "0xC0000005")
        self.assertTrue(av["is_crash"])

        so = decode_exit_code(0xC00000FD)
        self.assertEqual(so["name"], "STATUS_STACK_OVERFLOW")
        self.assertTrue(so["is_crash"])

        ok = decode_exit_code(0)
        self.assertEqual(ok["name"], "EXIT_OK")
        self.assertFalse(ok["is_crash"])

    def test_werfault_is_scoped_strictly_to_target_pids(self) -> None:
        session_wins = [{"hwnd": 100, "pid": 4242, "cls": "AppWin", "title": "MyApp"}]
        wer_wins = [{"hwnd": 999, "pid": 8888, "cls": "#32770", "title": "WerFault"}]

        # External process crashed (PID 9999 != 4242) -> must NOT false-positive!
        with (
            patch("win_gui_agent.crash.find_pids_by_name", return_value=[8888]),
            patch("win_gui_agent.crash._get_werfault_target_pid", return_value=9999),
            patch("win_gui_agent.crash.enum_all_windows", return_value=wer_wins),
        ):
            findings = detect_crashes_in_windows(session_wins, target_pids={4242})
            self.assertEqual(findings, [])

        # Target session process crashed (PID 4242 in target_pids) -> MUST detect!
        with (
            patch("win_gui_agent.crash.find_pids_by_name", return_value=[8888]),
            patch("win_gui_agent.crash._get_werfault_target_pid", return_value=4242),
            patch("win_gui_agent.crash.enum_all_windows", return_value=wer_wins),
        ):
            findings = detect_crashes_in_windows(session_wins, target_pids={4242})
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0]["detector"], "wer")

    def test_custom_crash_detector_plugin_registration(self) -> None:
        def _bugsplat(wins, _pids):
            return [{"detector": "bugsplat", "severity": "fatal", "hwnd": w["hwnd"]} for w in wins if "bugsplat" in w["title"].lower()]

        register_crash_detector("bugsplat", _bugsplat)
        try:
            with patch("win_gui_agent.crash.find_pids_by_name", return_value=[]):
                res = detect_crashes_in_windows([{"hwnd": 11, "pid": 1, "cls": "Dialog", "title": "BugSplat Crash Reporter"}])
                self.assertEqual(len(res), 1)
                self.assertEqual(res[0]["detector"], "bugsplat")
        finally:
            unregister_crash_detector("bugsplat")

    def test_detect_hung_windows_catches_frozen_message_loop_live(self) -> None:
        code = textwrap.dedent(
            """
            import ctypes, time
            from ctypes import wintypes as wt
            u32 = ctypes.windll.user32
            k32 = ctypes.windll.kernel32
            WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
            class WC(ctypes.Structure):
                _fields_ = [("s", wt.UINT), ("p", WNDPROC), ("ce", ctypes.c_int), ("we", ctypes.c_int),
                            ("hi", wt.HINSTANCE), ("ic", wt.HANDLE), ("cu", wt.HANDLE), ("br", wt.HANDLE),
                            ("mn", wt.LPCWSTR), ("cn", wt.LPCWSTR)]
            u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            u32.DefWindowProcW.restype = ctypes.c_ssize_t
            u32.CreateWindowExW.restype = wt.HWND
            hi = k32.GetModuleHandleW(None)
            pfn = WNDPROC(lambda h, m, w, l: u32.DefWindowProcW(h, m, w, l))
            wc = WC(0, pfn, 0, 0, hi, None, None, 6, None, "WgaHungWinTest")
            u32.RegisterClassW(ctypes.byref(wc))
            hw = u32.CreateWindowExW(0, "WgaHungWinTest", "HungWin", 0x10CF0000, 120, 120, 220, 120, None, None, hi, None)
            u32.ShowWindow(hw, 5)
            print(hw, flush=True)
            # Deliberately freeze message loop for 8 seconds
            time.sleep(8)
            """
        )
        proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            assert proc.stdout is not None
            hw = int(proc.stdout.readline().strip())
            time.sleep(0.15)
            hung = detect_hung_windows([{"hwnd": hw, "cls": "WgaHungWinTest", "title": "HungWin"}], timeout_ms=250)
            self.assertEqual(len(hung), 1)
            self.assertEqual(hung[0]["detector"], "hung_window")
        finally:
            proc.terminate()
            proc.wait(timeout=3)
            if proc.stdout:
                proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
