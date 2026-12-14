# -*- coding: utf-8 -*-
"""Tests for Issue #8: semantic controls (set_checkbox idempotency, select_option fallbacks, read_table, handle_file_dialog)."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

from win_gui_agent.semantic import handle_file_dialog, read_table, select_option, set_checkbox


class SemanticControlsTests(unittest.TestCase):
    def test_set_checkbox_is_idempotent_via_uia_toggle_pattern(self) -> None:
        fake_pat = MagicMock()
        fake_pat.ToggleState = 1  # already checked
        fake_node = MagicMock()
        fake_node.GetTogglePattern.return_value = fake_pat

        el = {"ref": 1, "hwnd": 0, "name": "Aceitar", "center_screen": [50, 50]}
        with patch("win_gui_agent.semantic._find_live_uia_node", return_value=fake_node):
            res = set_checkbox(100, el, checked=True)
            self.assertEqual(res["method"], "uia_already_set")
            self.assertFalse(res["changed"])
            fake_pat.Toggle.assert_not_called()

            res2 = set_checkbox(100, el, checked=False)
            self.assertEqual(res2["method"], "uia_toggle")
            self.assertTrue(res2["changed"])
            fake_pat.Toggle.assert_called_once()

    def test_select_option_uia_and_win32_combobox_fallback(self) -> None:
        item = MagicMock()
        item.ControlTypeName = "ListItemControl"
        item.Name = "Ativo"
        item.GetChildren.return_value = []
        sel_pat = MagicMock()
        item.GetSelectionItemPattern.return_value = sel_pat
        combo = MagicMock()
        combo.GetExpandCollapsePattern.return_value = None
        combo.GetChildren.return_value = [item]
        fake_root = MagicMock()
        fake_root.GetChildren.return_value = []

        el = {"ref": 2, "hwnd": 0, "name": "Status", "cls": "ComboBox", "center_screen": [50, 50]}
        with (
            patch("win_gui_agent.semantic._find_live_uia_node", return_value=combo),
            patch("win_gui_agent.semantic.auto.ControlFromHandle", return_value=fake_root),
        ):
            res = select_option(100, el, "Ativo")
            self.assertEqual(res["method"], "uia_select_option")
            self.assertEqual(res["selected"], "Ativo")
            sel_pat.Select.assert_called_once()

        # Win32 ComboBox CB_FINDSTRINGEXACT / CB_SETCURSEL fallback
        el_w32 = {"ref": 3, "hwnd": 400, "name": "Status", "cls": "TComboBox", "center_screen": [50, 50]}

        def fake_smto(_hwnd, _msg, _wp, _lp, _fl, _to, res_ptr):
            res_ptr._obj.value = 2
            return 1

        with (
            patch("win_gui_agent.semantic.u32.SendMessageTimeoutW", side_effect=fake_smto),
            patch("win_gui_agent.semantic.u32.PostMessageW", return_value=1),
            patch("win_gui_agent.semantic.u32.GetParent", return_value=100),
            patch("win_gui_agent.semantic.u32.GetDlgCtrlID", return_value=10),
        ):
            res_w = select_option(100, el_w32, "Inativo")
            self.assertEqual(res_w["method"], "win32_cb_setcursel")
            self.assertEqual(res_w["index"], 2)

    def test_read_table_uia_and_ocr_fallback_and_none(self) -> None:
        hdr_c1 = MagicMock(Name="Nome")
        hdr_c2 = MagicMock(Name="Valor")
        hdr = MagicMock(ControlTypeName="HeaderControl")
        hdr.GetChildren.return_value = [hdr_c1, hdr_c2]

        row_c1 = MagicMock(Name="Alice")
        row_c2 = MagicMock(Name="100")
        row1 = MagicMock(ControlTypeName="DataItemControl", Name="")
        row1.GetChildren.return_value = [row_c1, row_c2]

        grid = MagicMock(ControlTypeName="DataGridControl")
        grid.GetChildren.return_value = [hdr, row1]

        with patch("win_gui_agent.semantic._find_live_uia_node", return_value=grid):
            res = read_table(100, el={"ref": 5})
            self.assertEqual(res["source"], "uia")
            self.assertEqual(res["headers"], ["Nome", "Valor"])
            self.assertEqual(res["rows"], [["Alice", "100"]])

        # OCR fallback
        fake_ocr = {
            "lines": [
                {
                    "text": "Col1 Col2",
                    "words": [
                        {"text": "Col1", "rect": [10, 10, 40, 24], "center": [25, 17]},
                        {"text": "Col2", "rect": [100, 10, 130, 24], "center": [115, 17]},
                    ],
                },
                {
                    "text": "V1 V2",
                    "words": [
                        {"text": "V1", "rect": [10, 40, 35, 54], "center": [22, 47]},
                        {"text": "V2", "rect": [100, 40, 125, 54], "center": [112, 47]},
                    ],
                },
            ]
        }
        with (
            patch("win_gui_agent.semantic._find_live_uia_node", return_value=None),
            patch("win_gui_agent.semantic.auto.ControlFromHandle", side_effect=RuntimeError("no uia")),
            patch("win_gui_agent.semantic.capture_window_image", return_value=(True, "pw", Image.new("RGB", (200, 100)))),
            patch("win_gui_agent.semantic.run_windows_ocr", return_value=fake_ocr),
        ):
            res_ocr = read_table(100, use_ocr_fallback=True)
            self.assertEqual(res_ocr["source"], "ocr")
            self.assertEqual(res_ocr["headers"], ["Col1", "Col2"])
            self.assertEqual(res_ocr["rows"], [["V1", "V2"]])

            res_none = read_table(100, use_ocr_fallback=False)
            self.assertEqual(res_none["source"], "none")

    def test_handle_file_dialog_classic_and_enter_fallback_and_missing(self) -> None:
        with patch("win_gui_agent.semantic.enum_all_windows", return_value=[]):
            with self.assertRaises(RuntimeError):
                handle_file_dialog({1}, "demo.txt")

        fake_dlg = {"hwnd": 900, "cls": "#32770", "title": "Abrir"}
        fake_children = [{"hwnd": 901, "cls": "Edit", "text": ""}]
        fake_els = [{"ref": 1, "name": "Abrir", "control_type": "ButtonControl", "hwnd": 902, "center_screen": [10, 10]}]

        with (
            patch("win_gui_agent.semantic.enum_all_windows", return_value=[fake_dlg]),
            patch("win_gui_agent.semantic.list_child_controls", return_value=fake_children),
            patch("win_gui_agent.semantic.u32.GetDlgCtrlID", return_value=1148),
            patch("win_gui_agent.semantic.type_into", return_value={"chars_sent": 8}),
            patch("win_gui_agent.semantic.collect_elements", return_value=(fake_els, [], [])),
            patch("win_gui_agent.semantic.click_grounded_element", return_value={"method": "uia_invoke"}) as m_click,
            patch("win_gui_agent.semantic.time.sleep"),
        ):
            res = handle_file_dialog({1}, "demo.txt")
            self.assertEqual(res["edit_hwnd"], 901)
            self.assertEqual(res["confirm_detail"]["method"], "uia_invoke")
            m_click.assert_called_once()

        # Enter fallback when no matching confirm button exists
        with (
            patch("win_gui_agent.semantic.enum_all_windows", return_value=[fake_dlg]),
            patch("win_gui_agent.semantic.list_child_controls", return_value=fake_children),
            patch("win_gui_agent.semantic.u32.GetDlgCtrlID", return_value=1148),
            patch("win_gui_agent.semantic.type_into", return_value={"chars_sent": 8}),
            patch("win_gui_agent.semantic.collect_elements", return_value=([], [], [])),
            patch("win_gui_agent.semantic.time.sleep"),
        ):
            res2 = handle_file_dialog({1}, "demo.txt")
            self.assertEqual(res2["confirm_detail"]["method"], "enter_fallback")


if __name__ == "__main__":
    unittest.main()
