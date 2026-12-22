# -*- coding: utf-8 -*-
"""Five specialized autonomous engines and backend adapters for WinGuiAgent."""
from __future__ import annotations

from win_gui_agent.engines.adapter import (
    GuiBackendAdapter,
    VirtualDesktopAdapter,
    WindowsSessionAdapter,
    render_snapshot_svg,
)
from win_gui_agent.engines.execution import ExecutionEngine
from win_gui_agent.engines.perception import ElementMatch, PerceptionEngine, StateDiff
from win_gui_agent.engines.reasoning import ReasoningEngine
from win_gui_agent.engines.recovery import RecoveryEngine
from win_gui_agent.engines.verification import VerificationEngine

__all__ = [
    "ElementMatch",
    "ExecutionEngine",
    "GuiBackendAdapter",
    "PerceptionEngine",
    "ReasoningEngine",
    "RecoveryEngine",
    "StateDiff",
    "VerificationEngine",
    "VirtualDesktopAdapter",
    "WindowsSessionAdapter",
    "render_snapshot_svg",
]
