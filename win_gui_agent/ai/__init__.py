# -*- coding: utf-8 -*-
"""AI provider abstraction, multi-model routing, and context engineering for WinGuiAgent."""
from __future__ import annotations

from win_gui_agent.ai.context import ContextBudget, ContextEngineer, PreparedContext
from win_gui_agent.ai.providers import (
    AIProvider,
    AIResponse,
    AnthropicProvider,
    GeminiProvider,
    NullAIProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    ProviderRouter,
    ToolCallRequest,
    build_provider_from_config,
)

__all__ = [
    "AIProvider",
    "AIResponse",
    "AnthropicProvider",
    "ContextBudget",
    "ContextEngineer",
    "GeminiProvider",
    "NullAIProvider",
    "OllamaProvider",
    "OpenAICompatibleProvider",
    "PreparedContext",
    "ProviderRouter",
    "ToolCallRequest",
    "build_provider_from_config",
]
