# -*- coding: utf-8 -*-
"""Tests for Issue #8: Recorder v2 key mapping, F9 baseline checkpoint, chords, password masking & scenario export."""
from __future__ import annotations

import json
import pathlib
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from win_gui_agent.recorder import (
    VK_BACK,
    VK_CONTROL,
    VK_F9,
    VK_LBUTTON,
    _vk_to_char,
    export_recorded_scenario,
    record_human_session,
)


class RecorderTests(unittest.TestCase):
    def test_vk_to_char_maps_alphanumeric_and_space(self) -> None:
        self.assertEqual(_vk_to_char(ord("A"), False), "a")
        self.assertEqual(_vk_to_char(ord("A"), True), "A")
        self.assertEqual(_vk_to_char(ord("1"), False), "1")
        self.assertEqual(_vk_to_char(0x20, False), " ")
        self.assertIsNone(_vk_to_char(0x70, False))  # F1 -> None

    def test_record_human_session_captures_click_typing_password_chord_and_f9(self) -> None:
        # Initial sleep(1.0) before loop does NOT consume poll ticks
        ticks = [
            {VK_LBUTTON},
            set(),
            {ord("A")},
            set(),
            {ord("B")},
            set(),
            {VK_BACK},
            set(),
            {VK_CONTROL, ord("S")},
            set(),
            {VK_F9},
            set(),
        ]
        state = {"i": -1}

        def fake_poll():
            return None if state["i"] < len(ticks) else 0

        def fake_key_state(vk: int) -> int:
            idx = max(0, min(state["i"], len(ticks) - 1))
            return 0x8000 if vk in ticks[idx] else 0

        def fake_sleep(s: float) -> None:
            if s >= 0.5:
                state["i"] = 0  # initial startup sleep
            else:
                state["i"] += 1

        fake_proc = MagicMock()
        fake_proc.pid = 7777
        fake_proc.poll.side_effect = fake_poll

        def fake_get_tid(_hwnd, pid_ptr):
            pid_ptr._obj.value = 7777
            return 1

        def fake_cursor_pos(pt_ptr):
            pt_ptr._obj.x = 150
            pt_ptr._obj.y = 140
            return True

        fake_win = {"hwnd": 555, "cls": "LoginForm", "title": "Login"}
        fake_el = {"ref": 1, "automation_id": "txtPass", "name": "Senha", "is_password": True, "rel_rect": [10, 10, 200, 80]}

        with tempfile.TemporaryDirectory() as td:
            out_json = pathlib.Path(td) / "recorded.json"
            with (
                patch("win_gui_agent.recorder.subprocess.Popen", return_value=fake_proc),
                patch("win_gui_agent.recorder.get_process_tree_pids", return_value={7777}),
                patch("win_gui_agent.recorder.is_pid_alive", side_effect=lambda _pid: state["i"] < len(ticks)),
                patch("win_gui_agent.recorder.enum_all_windows", return_value=[fake_win]),
                patch("win_gui_agent.recorder.get_visual_rect", return_value=(100, 100, 400, 300)),
                patch("win_gui_agent.recorder.collect_elements", return_value=([fake_el], [], [])),
                patch("win_gui_agent.recorder.is_focused_password_control", return_value=True),
                patch("win_gui_agent.recorder.capture_window_png", return_value=(True, "pw", (0, 255), None)),
                patch("win_gui_agent.recorder.u32.GetForegroundWindow", return_value=555),
                patch("win_gui_agent.recorder.u32.GetWindowThreadProcessId", side_effect=fake_get_tid),
                patch("win_gui_agent.recorder.u32.GetAsyncKeyState", side_effect=fake_key_state),
                patch("win_gui_agent.recorder.u32.GetCursorPos", side_effect=fake_cursor_pos),
                patch("win_gui_agent.recorder.time.sleep", side_effect=fake_sleep),
            ):
                res = record_human_session("fake.exe", out_json, duration_s=10.0, poll_s=0.01)

            self.assertTrue(out_json.is_file())
            sc = json.loads(out_json.read_text(encoding="utf-8"))
            actions = [s["action"] for s in sc["steps"]]
            self.assertIn("start", actions)
            self.assertIn("click", actions)
            self.assertIn("type", actions)
            self.assertIn("key", actions)
            self.assertIn("assert", actions)

            # Password must be masked via placeholder, never plaintext 'a'
            type_steps = [s for s in sc["steps"] if s["action"] == "type"]
            self.assertTrue(type_steps[0]["secret"])
            self.assertEqual(type_steps[0]["text"], "${SECRET_1}")

            # CTRL+S chord recorded
            key_steps = [s for s in sc["steps"] if s["action"] == "key"]
            self.assertEqual(key_steps[0]["key"], "CTRL+S")

            # F9 visual_match checkpoint recorded
            vis_steps = [s for s in sc["steps"] if s["action"] == "assert" and s.get("kind") == "visual_match"]
            self.assertEqual(len(vis_steps), 1)
            self.assertGreaterEqual(res["step_count"], 5)

    def test_export_recorded_scenario_without_no_crash(self) -> None:
        res = export_recorded_scenario("clean", [{"action": "click", "name": "OK"}], append_no_crash=False)
        self.assertEqual(res["step_count"], 1)
        self.assertEqual(res["scenario"]["steps"][0]["name"], "OK")


if __name__ == "__main__":
    unittest.main()
