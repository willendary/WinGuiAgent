# -*- coding: utf-8 -*-
"""Tests for Issue #5: structured JSON logging, secret scrubbing, clean MCP stdout, and WinGuiSettings precedence."""
from __future__ import annotations

import io
import json
import logging
import pathlib
import subprocess
import sys
import tempfile
import unittest

from win_gui_agent.config import WinGuiSettings
from win_gui_agent.logging_config import (
    JsonLogFormatter,
    configure_logging,
    get_logger,
    log_context,
    scrub_secrets,
    scrub_text,
)


class LoggingAndSettingsTests(unittest.TestCase):
    def test_settings_precedence_cli_over_env_over_toml_over_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = pathlib.Path(td) / "win-gui-agent.toml"
            cfg.write_text(
                '[win_gui_agent]\nport = 19001\nsecurity_mode = "test_sandbox"\nauto_wait_s = 3.5\nmax_sessions = 8\n',
                encoding="utf-8",
            )
            env = {
                "WINGUI_PORT": "19002",
                "WINGUI_SECURITY_MODE": "read_only",
                "WINGUI_AUTH_TOKEN": "tok-env-123",
            }
            cli = {"port": 19003, "max_sessions": 4}

            s = WinGuiSettings.load(config_path=cfg, cli_overrides=cli, env=env)
            self.assertEqual(s.port, 19003)               # CLI wins over env & toml
            self.assertEqual(s.security_mode, "read_only") # env wins over toml
            self.assertEqual(s.auto_wait_s, 3.5)          # toml wins over default
            self.assertEqual(s.max_sessions, 4)           # CLI wins over toml
            self.assertEqual(s.auth_token, "tok-env-123") # env value
            self.assertEqual(s.host, "127.0.0.1")         # default preserved

    def test_structured_json_logging_correlation_and_secret_scrubbing(self) -> None:
        self.assertEqual(scrub_text("Authorization: Bearer abc.def.ghi"), "Authorization: Bearer ***")
        self.assertEqual(scrub_text("isql -password masterkey db.fdb"), "isql -password *** db.fdb")
        scrubbed = scrub_secrets({"password": "p1", "nested": [{"token": "t1"}, {"secret": True, "text": "s1"}]})
        self.assertEqual(scrubbed["password"], "***")
        self.assertEqual(scrubbed["nested"][0]["token"], "***")
        self.assertEqual(scrubbed["nested"][1]["text"], "***")

        with tempfile.TemporaryDirectory() as td:
            log_file = pathlib.Path(td) / "session.log.jsonl"
            configure_logging(level="DEBUG", json_format=True, log_file=log_file, enable_stderr=False)
            log = get_logger("unit_test")
            with log_context(session_id="sess_alpha", trace_id="tr_001", action="click"):
                log.info("click Bearer secret_tok", extra={"data": {"api_key": "k123", "ref": 4}})
            # Flush and close file handler cleanly before reading/cleaning tempdir
            configure_logging(level="WARNING", enable_stderr=False)

            lines = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1)
            rec = lines[0]
            self.assertEqual(rec["session_id"], "sess_alpha")
            self.assertEqual(rec["trace_id"], "tr_001")
            self.assertEqual(rec["action"], "click")
            self.assertNotIn("secret_tok", rec["message"])
            self.assertEqual(rec["data"]["api_key"], "***")
            self.assertEqual(rec["data"]["ref"], 4)

    def test_mcp_stdout_remains_pure_jsonrpc_even_with_debug_logging(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = dict(**__import__("os").environ, WINGUI_LOG_LEVEL="DEBUG")
            msg = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
            proc = subprocess.run(
                [sys.executable, "-m", "win_gui_agent", "mcp", "--out-dir", td],
                input=msg,
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=15,
                check=True,
            )
            lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1)
            parsed = json.loads(lines[0])
            self.assertEqual(parsed["id"], 1)


if __name__ == "__main__":
    unittest.main()
