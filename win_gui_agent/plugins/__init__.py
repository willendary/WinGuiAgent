# -*- coding: utf-8 -*-
"""Extensible plugin system with permissions, lifecycle, subprocess isolation, and built-in plugins."""
from __future__ import annotations

from win_gui_agent.plugins.manager import (
    BasePlugin,
    BrowserUrlPlugin,
    ExcelCsvPlugin,
    IsolatedPluginRunner,
    OcrPatternPlugin,
    PluginManifest,
    PluginManager,
    PluginPermission,
    SqliteDatabasePlugin,
    create_default_plugin_manager,
)

__all__ = [
    "BasePlugin",
    "BrowserUrlPlugin",
    "ExcelCsvPlugin",
    "IsolatedPluginRunner",
    "OcrPatternPlugin",
    "PluginManifest",
    "PluginManager",
    "PluginPermission",
    "SqliteDatabasePlugin",
    "create_default_plugin_manager",
]
