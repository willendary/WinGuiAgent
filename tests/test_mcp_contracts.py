# -*- coding: utf-8 -*-
"""Tests for Issue #11: MCP schema validation, typed errors, resources/read, prompts/get, adaptive image cap & session hygiene."""
from __future__ import annotations

import json
import pathlib
import tempfile
import unittest

import numpy as np
from PIL import Image

from win_gui_agent.errors import ErrorCode
from win_gui_agent.mcp_server import TOOLS, McpServer


class McpContractsResourcesAndPromptsTests(unittest.TestCase):
    def test_schema_validation_rejects_missing_required_and_bad_types(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            srv = McpServer(out_dir=td)
            try:
                # Missing required 'old_exe', 'new_exe', 'scenario'
                resp = srv.handle_request(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "gui_compare_builds", "arguments": {"old_exe": "a.exe"}},
                    }
                )
                assert resp is not None
                self.assertTrue(resp["result"]["isError"])
                err = json.loads(resp["result"]["content"][0]["text"])
                self.assertEqual(err["error_code"], str(ErrorCode.INVALID_ARGUMENT))
                self.assertIn("new_exe", err["details"]["missing_fields"])
                self.assertIn("scenario", err["details"]["missing_fields"])

                # Wrong primitive type (ref must be integer)
                resp2 = srv.handle_request(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "gui_click", "arguments": {"ref": "not-an-int"}},
                    }
                )
                assert resp2 is not None
                self.assertTrue(resp2["result"]["isError"])
                err2 = json.loads(resp2["result"]["content"][0]["text"])
                self.assertEqual(err2["error_code"], str(ErrorCode.INVALID_ARGUMENT))

                # Invalid enum value on gui_assert kind
                resp3 = srv.handle_request(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "gui_assert", "arguments": {"kind": "nonexistent_kind"}},
                    }
                )
                assert resp3 is not None
                self.assertTrue(resp3["result"]["isError"])
                err3 = json.loads(resp3["result"]["content"][0]["text"])
                self.assertEqual(err3["error_code"], str(ErrorCode.INVALID_ARGUMENT))
            finally:
                srv.shutdown()

    def test_mcp_resources_list_templates_and_read(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            srv = McpServer(out_dir=td)
            try:
                init = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                assert init is not None
                caps = init["result"]["capabilities"]
                self.assertIn("resources", caps)
                self.assertIn("prompts", caps)

                rlist = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "resources/list", "params": {}})
                assert rlist is not None
                uris = {r["uri"] for r in rlist["result"]["resources"]}
                self.assertIn("wga://sessions", uris)
                self.assertIn("wga://policy", uris)
                self.assertIn("wga://session/default/health", uris)

                rtmpl = srv.handle_request({"jsonrpc": "2.0", "id": 3, "method": "resources/templates/list", "params": {}})
                assert rtmpl is not None
                self.assertEqual(len(rtmpl["result"]["resourceTemplates"]), 1)

                rread = srv.handle_request(
                    {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "wga://policy"}}
                )
                assert rread is not None
                pol_body = json.loads(rread["result"]["contents"][0]["text"])
                self.assertIn("mode", pol_body)

                # Reading unknown session returns error without creating phantom session
                rbad = srv.handle_request(
                    {"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": "wga://session/ghost/health"}}
                )
                assert rbad is not None
                self.assertIn("error", rbad)
                self.assertFalse(srv.manager.has("ghost"))
            finally:
                srv.shutdown()

    def test_mcp_prompts_list_and_get(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            srv = McpServer(out_dir=td)
            try:
                plist = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "prompts/list", "params": {}})
                assert plist is not None
                names = {p["name"] for p in plist["result"]["prompts"]}
                self.assertEqual(names, {"audit-screen", "investigate-failure", "compare-builds", "exploratory-qa"})

                pget = srv.handle_request(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "prompts/get",
                        "params": {"name": "investigate-failure", "arguments": {"symptom": "Button click ignored"}},
                    }
                )
                assert pget is not None
                self.assertIn("Button click ignored", pget["result"]["messages"][0]["content"]["text"])
            finally:
                srv.shutdown()

    def test_adaptive_image_byte_cap_and_non_creating_session_call(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            srv = McpServer(out_dir=td, max_image_bytes=32_000)
            try:
                # Noisy image produces >32KB PNG -> must fall back to JPEG automatically
                rng = np.random.default_rng(7)
                arr = rng.integers(0, 255, size=(400, 600, 3), dtype=np.uint8)
                p = pathlib.Path(td) / "noisy.png"
                Image.fromarray(arr).save(p)
                b64, scale, mime = srv._encode_image_for_mcp(p, max_w=1280)
                self.assertEqual(scale, 1.0)
                self.assertEqual(mime, "image/jpeg")
                self.assertTrue(len(b64) > 0)

                # Calling non-start tool on nonexistent named session must fail cleanly without leaking a session
                resp = srv.handle_request(
                    {
                        "jsonrpc": "2.0",
                        "id": 9,
                        "method": "tools/call",
                        "params": {"name": "gui_perf", "arguments": {"session": "does_not_exist"}},
                    }
                )
                assert resp is not None
                self.assertTrue(resp["result"]["isError"])
                err = json.loads(resp["result"]["content"][0]["text"])
                self.assertEqual(err["error_code"], str(ErrorCode.SESSION_NOT_FOUND))
                self.assertFalse(srv.manager.has("does_not_exist"))
            finally:
                srv.shutdown()

    def test_all_37_tools_have_valid_schemas_and_lean_count(self) -> None:
        self.assertEqual(len(TOOLS), 37)
        names = [t["name"] for t in TOOLS]
        self.assertEqual(len(names), len(set(names)))
        for t in TOOLS:
            self.assertIn("inputSchema", t)
            self.assertEqual(t["inputSchema"].get("type"), "object")


if __name__ == "__main__":
    unittest.main()
