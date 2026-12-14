# -*- coding: utf-8 -*-
"""Tests for Win32 backend helpers, key chords, process tree, crash detection, and element grounding."""
from __future__ import annotations

import os
import unittest

from win_gui_agent.crash import detect_crashes_in_windows
from win_gui_agent.grounding import resolve_element
from win_gui_agent.win32_backend import (
    get_process_tree_pids,
    is_pid_alive,
    match_menu_item,
    parse_key_chord,
)


class GroundingAndWin32Tests(unittest.TestCase):
    def test_parse_key_chord_supports_modifiers_and_shortcuts(self) -> None:
        mods, vk, main = parse_key_chord("CTRL+SHIFT+S")
        self.assertEqual(mods, ["CTRL", "SHIFT"])
        self.assertEqual(main, "S")
        self.assertEqual(vk, ord("S"))

        mods2, vk2, main2 = parse_key_chord("^a")
        self.assertEqual(mods2, ["CTRL"])
        self.assertEqual(main2, "A")
        self.assertEqual(vk2, ord("A"))

        mods3, vk3, main3 = parse_key_chord("ALT+F4")
        self.assertEqual(mods3, ["ALT"])
        self.assertEqual(main3, "F4")
        self.assertEqual(vk3, 0x73)

        with self.assertRaises(ValueError):
            parse_key_chord("INVALID_KEY_XYZ")

    def test_match_menu_item_resolves_nested_and_ampersand_paths(self) -> None:
        items = [
            {"path": "Arquivo", "label": "Arquivo", "id": None, "enabled": True, "has_submenu": True, "source": "hmenu"},
            {"path": "Arquivo > Salvar...", "label": "Salvar...", "id": 101, "enabled": True, "has_submenu": False, "source": "hmenu"},
            {"path": "Editar", "label": "Editar", "id": None, "enabled": True, "has_submenu": False, "source": "uia"},
        ]
        found = match_menu_item(items, "Arquivo > &Salvar...")
        self.assertEqual(found["id"], 101)
        found_short = match_menu_item(items, "Salvar...")
        self.assertEqual(found_short["id"], 101)
        found_uia = match_menu_item(items, "Editar")
        self.assertEqual(found_uia["source"], "uia")

    def test_resolve_element_priority_and_filters(self) -> None:
        elements = [
            {
                "ref": 1,
                "hwnd": 1001,
                "child_idx": 0,
                "control_type": "EditControl",
                "name": "Nome",
                "text": "Maria",
                "automation_id": "txtNome",
                "rect": [0, 0, 100, 25],
                "center_screen": [50, 12],
            },
            {
                "ref": 2,
                "hwnd": 1002,
                "child_idx": 1,
                "control_type": "ButtonControl",
                "name": "&Salvar",
                "text": "&Salvar",
                "automation_id": "btnSalvar",
                "rect": [0, 30, 100, 60],
                "center_screen": [50, 45],
            },
        ]
        el, how = resolve_element(elements, ref=2)
        self.assertEqual(el["hwnd"], 1002)
        self.assertEqual(how, "ref:2")

        el_aid, _ = resolve_element(elements, automation_id="txtNome")
        self.assertEqual(el_aid["ref"], 1)

        el_name, _ = resolve_element(elements, name="salvar", control_type="Button")
        self.assertEqual(el_name["ref"], 2)

        el_idx, _ = resolve_element(elements, child_idx=0)
        self.assertEqual(el_idx["ref"], 1)

    def test_process_tree_includes_current_pid(self) -> None:
        mypid = os.getpid()
        self.assertTrue(is_pid_alive(mypid))
        tree = get_process_tree_pids(mypid)
        self.assertIn(mypid, tree)

    def test_detect_crashes_in_windows_flags_madexcept_only_when_present(self) -> None:
        normal = [{"hwnd": 10, "cls": "TfmMain", "title": "Meu App"}]
        self.assertEqual(detect_crashes_in_windows(normal), [])

        crashed = [{"hwnd": 20, "cls": "madExceptWndClass", "title": "Exception"}]
        findings = detect_crashes_in_windows(crashed)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["detector"], "madexcept")


if __name__ == "__main__":
    unittest.main()
