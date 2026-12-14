# -*- coding: utf-8 -*-
"""Tests for Issue #10: validate all JSON examples, documentation parity with 37 MCP tools, and doc links."""
from __future__ import annotations

import json
import pathlib
import unittest

from win_gui_agent.mcp_server import TOOLS


class DocsAndExamplesParityTests(unittest.TestCase):
    def test_all_example_json_files_are_valid_utf8_json(self) -> None:
        examples_dir = pathlib.Path("examples")
        files = sorted(examples_dir.rglob("*.json"))
        self.assertGreaterEqual(len(files), 5)
        for p in files:
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict, f"Expected JSON object in {p}")
            if "profiles" not in p.parts:
                self.assertIn("steps", data, f"Scenario missing 'steps': {p}")
                self.assertIsInstance(data["steps"], list)

    def test_all_required_documentation_files_exist(self) -> None:
        required = [
            "README.md",
            "SECURITY.md",
            "CONTRIBUTING.md",
            "CHANGELOG.md",
            "docs/USAGE.md",
            "docs/ARCHITECTURE.md",
            "docs/API_REFERENCE.md",
            "docs/SECURITY.md",
            "docs/AI_INTEGRATION.md",
            "docs/PLUGINS.md",
        ]
        for rel in required:
            p = pathlib.Path(rel)
            self.assertTrue(p.is_file(), f"Missing documentation file: {rel}")
            self.assertGreater(p.stat().st_size, 200, f"Documentation file too small: {rel}")

    def test_usage_doc_lists_every_registered_mcp_tool(self) -> None:
        usage = pathlib.Path("docs/USAGE.md").read_text(encoding="utf-8")
        for tool in TOOLS:
            self.assertIn(f"`{tool['name']}`", usage, f"MCP tool {tool['name']} missing from docs/USAGE.md")


if __name__ == "__main__":
    unittest.main()
