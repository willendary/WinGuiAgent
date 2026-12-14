# -*- coding: utf-8 -*-
"""Tests for Issue #9: `wga doctor` environment diagnostics and pyproject optional dependencies."""
from __future__ import annotations

import io
import json
import pathlib
import tomllib
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from win_gui_agent.client import main as cli_main
from win_gui_agent.doctor import format_doctor_text, run_doctor


class DoctorAndPackagingTests(unittest.TestCase):
    def test_run_doctor_structure_and_text_formatting(self) -> None:
        rep = run_doctor(port=19876, check_winrt=False)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["fail_count"], 0)
        names = {c["name"] for c in rep["checks"]}
        for expected in ("os_windows", "python_runtime", "core_dependencies", "optional_extras", "dpi_awareness", "uac_elevation", "daemon_port", "mcp_integration"):
            self.assertIn(expected, names)

        txt = format_doctor_text(rep)
        self.assertIn("WinGuiAgent Doctor", txt)
        self.assertIn("[PASS]", txt)

    def test_cli_doctor_json_mode(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["doctor", "--json", "--fast", "--port", "19877"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertTrue(data["ok"])
        self.assertGreaterEqual(len(data["checks"]), 8)

    def test_doctor_reports_fail_when_core_dependency_missing(self) -> None:
        with patch("win_gui_agent.doctor._check_pkg", return_value=(False, None)):
            rep = run_doctor(port=19878, check_winrt=False)
            self.assertFalse(rep["ok"])
            self.assertGreaterEqual(rep["fail_count"], 1)

    def test_pyproject_declares_optional_extras(self) -> None:
        raw = tomllib.loads(pathlib.Path("pyproject.toml").read_text(encoding="utf-8"))
        extras = raw["project"]["optional-dependencies"]
        for key in ("gpu", "pdf", "db", "dev", "all"):
            self.assertIn(key, extras)
        self.assertTrue(any("mss" in dep for dep in extras["gpu"]))


if __name__ == "__main__":
    unittest.main()
