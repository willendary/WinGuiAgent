# -*- coding: utf-8 -*-
"""Tests for Issue #8: CLI client argument parsing, helper parsers, auth headers, payload dispatch & exit codes."""
from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from win_gui_agent.client import (
    _auth_headers,
    _parse_ignore_rects,
    _parse_kv_list,
    _parse_viewports,
    build_parser,
    main as cli_main,
)


class CliClientTests(unittest.TestCase):
    def test_helper_parsers_and_auth_headers(self) -> None:
        self.assertEqual(_parse_kv_list(["A=1", "B=two=2"]), {"A": "1", "B": "two=2"})
        with self.assertRaises(ValueError):
            _parse_kv_list(["NO_EQUALS"])

        self.assertEqual(_parse_ignore_rects(["1,2,3,4", "10, 20, 30, 40"]), [[1, 2, 3, 4], [10, 20, 30, 40]])
        with self.assertRaises(ValueError):
            _parse_ignore_rects(["1,2,3"])

        self.assertEqual(_parse_viewports(["1024x768", "maximize"]), [[1024, 768], "maximize"])
        with self.assertRaises(ValueError):
            _parse_viewports(["invalid"])

        hdrs = _auth_headers("tok99", is_json=True)
        self.assertEqual(hdrs["Content-Type"], "application/json")
        self.assertEqual(hdrs["Authorization"], "Bearer tok99")

    def test_parser_covers_all_core_subcommands(self) -> None:
        p = build_parser()
        samples = [
            ["serve", "--out-dir", "runs/s1", "--host", "127.0.0.1", "--port", "18888", "--security-mode", "read_only"],
            ["mcp", "--out-dir", "runs/mcp"],
            ["doctor", "--json", "--fast"],
            ["health", "--session", "v2"],
            ["sessions"],
            ["diff-sessions", "--session-a", "v1", "--session-b", "v2", "--min-ssim", "0.98"],
            ["compare-builds", "--old", "a.exe", "--new", "b.exe", "--scenario", "sc.json"],
            ["windows", "--all"],
            ["start", "--exe", "notepad.exe", "--auto-wait", "5", "--sandbox", "tempdir", "--record-video"],
            ["attach", "--title", "Bloco"],
            ["inspect", "--compact", "--delta", "--grid", "--ocr-enrich"],
            ["screenshot", "--filename", "a.png", "--prefer-gpu"],
            ["crop", "--ref", "2", "--zoom", "2.0", "--ocr"],
            ["lint", "--ocr"],
            ["responsive-audit", "--viewport", "1024x768", "--viewport", "1280x720"],
            ["a11y-audit", "--max-tabs", "20", "--no-tab-order"],
            ["perf"],
            ["approve-baseline", "--baseline", "b.png"],
            ["click", "--name", "Salvar", "--timeout", "4"],
            ["hover", "--ref", "3"],
            ["drag", "--from-ref", "1", "--to-ref", "2"],
            ["scroll", "--delta", "-3"],
            ["type", "--ref", "2", "--text", "ola", "--secret", "--enter"],
            ["key", "--key", "CTRL+S"],
            ["menu", "--invoke", "Arquivo > Salvar"],
            ["window", "--action", "resize", "--w", "1280", "--h", "720"],
            ["select", "--name", "Status", "--option", "Ativo"],
            ["checkbox", "--name", "Aceitar"],
            ["table", "--max-rows", "25"],
            ["file-dialog", "--path", "a.txt"],
            ["clipboard", "--set", "abc"],
            ["ocr", "--query", "Total"],
            ["find-image", "--template", "icon.png", "--multi-scale"],
            ["diff", "--baseline", "b.png", "--max-shift", "1", "--min-ssim", "0.98"],
            ["wait", "--stable", "--timeout", "10"],
            ["assert", "--kind", "perf_budget", "--max-ram-mb", "300"],
            ["crash"],
            ["query", "--sql", "SELECT 1"],
            ["export-scenario", "--name", "demo"],
            ["prune", "--max-age-hours", "12"],
            ["stop", "--shutdown"],
            ["run", "sc.json", "--gif"],
            ["record", "--exe", "notepad.exe", "--out", "rec.json"],
        ]
        for argv in samples:
            ns = p.parse_args(argv)
            self.assertEqual(ns.cmd, argv[0])

    def test_main_dispatch_and_exit_codes_for_pass_and_fail(self) -> None:
        buf = io.StringIO()
        with patch("win_gui_agent.client._post", return_value={"passed": True, "kind": "no_crash"}) as m_post:
            with redirect_stdout(buf):
                rc = cli_main(["assert", "--kind", "no_crash", "--session", "s1"])
            self.assertEqual(rc, 0)
            self.assertEqual(m_post.call_args.args[1], "/assert")
            self.assertEqual(m_post.call_args.args[2]["session"], "s1")

        buf2 = io.StringIO()
        with patch("win_gui_agent.client._post", return_value={"passed": False, "kind": "layout_clean"}):
            with redirect_stdout(buf2):
                rc2 = cli_main(["assert", "--kind", "layout_clean", "--strict"])
            self.assertEqual(rc2, 2)

        buf3 = io.StringIO()
        with patch("win_gui_agent.client.run_scenario", return_value={"passed": False, "failed_steps": 1}):
            with redirect_stdout(buf3):
                rc3 = cli_main(["run", "fake.json"])
            self.assertEqual(rc3, 2)

        buf4 = io.StringIO()
        with patch("win_gui_agent.client._get", return_value={"ok": True, "active_pid": 123}) as m_get:
            with redirect_stdout(buf4):
                rc4 = cli_main(["health", "--session", "alpha"])
            self.assertEqual(rc4, 0)
            self.assertIn("session=alpha", m_get.call_args.args[1])
            self.assertTrue(json.loads(buf4.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
