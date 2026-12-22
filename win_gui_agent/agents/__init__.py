# -*- coding: utf-8 -*-
"""Specialized multi-agent layer for WinGuiAgent v2.0."""
from __future__ import annotations

from win_gui_agent.agents.base import BaseAgent
from win_gui_agent.agents.orchestrator import OrchestratorAgent
from win_gui_agent.agents.specialized import (
    ExecutionAgent,
    PlanningAgent,
    RecoveryAgent,
    SecurityAgent,
    ValidationAgent,
    VisionAgent,
)

__all__ = [
    "BaseAgent",
    "ExecutionAgent",
    "OrchestratorAgent",
    "PlanningAgent",
    "RecoveryAgent",
    "SecurityAgent",
    "ValidationAgent",
    "VisionAgent",
]
