# -*- coding: utf-8 -*-
"""Ergonomic Python test client and optional pytest plugin (`gui_agent` fixture) for WinGuiAgent."""
from __future__ import annotations

import pathlib
import tempfile
import unittest
from typing import Any

from win_gui_agent.daemon import GuiSessionController


class GuiTestClient:
    """High-level Pythonic wrapper over GuiSessionController for pytest and unittest suites."""

    def __init__(self, out_dir: str | pathlib.Path) -> None:
        self.out_dir = pathlib.Path(out_dir).resolve()
        self.controller = GuiSessionController(out_dir=self.out_dir)

    def start(self, exe_path: str, **kwargs: Any) -> dict[str, Any]:
        return self.controller.start({"exe_path": exe_path, **kwargs})

    def attach(self, **kwargs: Any) -> dict[str, Any]:
        return self.controller.attach(kwargs)

    def inspect(self, **kwargs: Any) -> dict[str, Any]:
        return self.controller.inspect(kwargs)

    def click(self, **kwargs: Any) -> dict[str, Any]:
        return self.controller.click(kwargs)

    def type(self, text: str, **kwargs: Any) -> dict[str, Any]:
        return self.controller.type_text({"text": text, **kwargs})

    def key(self, key: str, **kwargs: Any) -> dict[str, Any]:
        return self.controller.key({"key": key, **kwargs})

    def select(self, option: str, **kwargs: Any) -> dict[str, Any]:
        return self.controller.select_option({"option": option, **kwargs})

    def checkbox(self, checked: bool = True, **kwargs: Any) -> dict[str, Any]:
        return self.controller.set_checkbox({"checked": checked, **kwargs})

    def wait(self, **kwargs: Any) -> dict[str, Any]:
        return self.controller.wait(kwargs)

    def lint(self, **kwargs: Any) -> dict[str, Any]:
        return self.controller.lint(kwargs)

    def responsive_audit(self, **kwargs: Any) -> dict[str, Any]:
        return self.controller.responsive_audit(kwargs)

    def a11y_audit(self, **kwargs: Any) -> dict[str, Any]:
        return self.controller.a11y_audit(kwargs)

    def assert_text(self, text: str, **kwargs: Any) -> dict[str, Any]:
        res = self.controller.assert_state({"kind": "text_visible", "text": text, **kwargs})
        assert res["passed"], res["message"]
        return res

    def assert_visual(self, baseline: str | pathlib.Path, **kwargs: Any) -> dict[str, Any]:
        res = self.controller.assert_state({"kind": "visual_match", "baseline": str(baseline), **kwargs})
        assert res["passed"], res["message"]
        return res

    def assert_layout(self, **kwargs: Any) -> dict[str, Any]:
        res = self.controller.assert_state({"kind": "layout_clean", **kwargs})
        assert res["passed"], res["message"]
        return res

    def assert_no_crash(self) -> dict[str, Any]:
        res = self.controller.assert_state({"kind": "no_crash"})
        assert res["passed"], res["message"]
        return res

    def assert_perf(self, **budget: Any) -> dict[str, Any]:
        res = self.controller.assert_state({"kind": "perf_budget", **budget})
        assert res["passed"], res["message"]
        return res

    def stop(self, **kwargs: Any) -> dict[str, Any]:
        return self.controller.stop(kwargs)

    def close(self, kill_attached: bool = False) -> dict[str, Any]:
        return self.controller.close(kill_attached=kill_attached)

    def __enter__(self) -> "GuiTestClient":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


class GuiTestCase(unittest.TestCase):
    """Unittest base class providing a self-cleaning `self.gui` visual test client."""

    def setUp(self) -> None:
        super().setUp()
        self._gui_tmp = tempfile.TemporaryDirectory(prefix="wga_ut_")
        self.gui = GuiTestClient(out_dir=self._gui_tmp.name)

    def tearDown(self) -> None:
        try:
            self.gui.close()
        finally:
            self._gui_tmp.cleanup()
        super().tearDown()


# Auto-register pytest fixture when pytest is installed
try:
    import pytest

    @pytest.fixture
    def gui_agent(tmp_path: pathlib.Path):
        client = GuiTestClient(out_dir=tmp_path / "gui_shots")
        try:
            yield client
        finally:
            client.close()
except ImportError:  # pragma: no cover
    pass
