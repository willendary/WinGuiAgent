# -*- coding: utf-8 -*-
"""Tests for Issue #4: standardized WinGuiError hierarchy, typed contracts, and modular re-export compatibility."""
from __future__ import annotations

from dataclasses import dataclass
import json
import tempfile
import unittest

from win_gui_agent import daemon, http_server, vision, vision_ocr, win32_backend, win32_menus
from win_gui_agent.errors import (
    ActionTimeoutError,
    ElementNotFoundError,
    ErrorCode,
    InvalidArgumentError,
    PathNotAllowedError,
    PolicyDeniedError,
    ProcessNotRunningError,
    SessionLimitError,
    SessionNotFoundError,
    UipiBlockedError,
    WindowNotFoundError,
    WinGuiError,
    serialize_error,
)
from win_gui_agent.grounding import resolve_element
from win_gui_agent.mcp_server import McpServer
from win_gui_agent.models import SCHEMA_VERSION, to_contract_dict


@dataclass
class _DummyModel:
    name: str
    count: int


class ErrorsContractsAndModularityTests(unittest.TestCase):
    def test_error_hierarchy_preserves_builtin_compat_and_serializes(self) -> None:
        cases = [
            (InvalidArgumentError("bad"), ValueError, 400, ErrorCode.INVALID_ARGUMENT),
            (PolicyDeniedError("denied"), PermissionError, 403, ErrorCode.POLICY_DENIED),
            (PathNotAllowedError("outside"), PermissionError, 403, ErrorCode.PATH_NOT_ALLOWED),
            (UipiBlockedError("uipi"), PermissionError, 403, ErrorCode.UIPI_BLOCKED),
            (SessionNotFoundError("no sess"), KeyError, 404, ErrorCode.SESSION_NOT_FOUND),
            (WindowNotFoundError("no win"), RuntimeError, 404, ErrorCode.WINDOW_NOT_FOUND),
            (ElementNotFoundError("no el"), RuntimeError, 404, ErrorCode.ELEMENT_NOT_FOUND),
            (ActionTimeoutError("slow"), TimeoutError, 408, ErrorCode.TIMEOUT),
            (ProcessNotRunningError("dead"), RuntimeError, 409, ErrorCode.PROCESS_NOT_RUNNING),
            (SessionLimitError("full"), RuntimeError, 429, ErrorCode.SESSION_LIMIT_EXCEEDED),
        ]
        for err, builtin_cls, expected_status, expected_code in cases:
            self.assertIsInstance(err, WinGuiError)
            self.assertIsInstance(err, builtin_cls)
            status, payload = serialize_error(err)
            self.assertEqual(status, expected_status)
            self.assertEqual(payload["error_code"], str(expected_code))
            self.assertEqual(payload["error_type"], type(err).__name__)

        # Standard Python exceptions also map cleanly
        st, p = serialize_error(ValueError("bad val"))
        self.assertEqual(st, 400)
        self.assertEqual(p["error_code"], str(ErrorCode.INVALID_ARGUMENT))

    def test_grounding_and_mcp_emit_structured_error_codes(self) -> None:
        with self.assertRaises(ElementNotFoundError) as ctx:
            resolve_element([], ref=99)
        self.assertEqual(ctx.exception.code, ErrorCode.ELEMENT_NOT_FOUND)
        self.assertTrue(ctx.exception.retryable)

        with tempfile.TemporaryDirectory() as td:
            srv = McpServer(out_dir=td)
            try:
                resp = srv.handle_request(
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "no_such_tool", "arguments": {}}}
                )
                assert resp is not None
                self.assertTrue(resp["result"]["isError"])
                body = json.loads(resp["result"]["content"][0]["text"])
                self.assertEqual(body["error_code"], str(ErrorCode.INVALID_ARGUMENT))
            finally:
                srv.shutdown()

    def test_modular_facades_maintain_full_backward_compatibility(self) -> None:
        self.assertIs(daemon.serve, http_server.serve)
        self.assertIs(daemon._ReuseThreadingHTTPServer, http_server._ReuseThreadingHTTPServer)
        self.assertIs(vision.run_windows_ocr, vision_ocr.run_windows_ocr)
        self.assertIs(vision.find_text_in_ocr, vision_ocr.find_text_in_ocr)
        self.assertIs(vision._PersistentWinRtOcrWorker, vision_ocr._PersistentWinRtOcrWorker)
        self.assertIs(win32_backend.manage_window, win32_menus.manage_window)
        self.assertIs(win32_backend.list_menu_items, win32_menus.list_menu_items)
        self.assertIs(win32_backend.match_menu_item, win32_menus.match_menu_item)
        self.assertIs(win32_backend.invoke_menu_item, win32_menus.invoke_menu_item)

    def test_models_contract_helpers(self) -> None:
        self.assertTrue(SCHEMA_VERSION)
        self.assertEqual(to_contract_dict(_DummyModel("ok", 3)), {"name": "ok", "count": 3})


if __name__ == "__main__":
    unittest.main()
