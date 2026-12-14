# -*- coding: utf-8 -*-
"""Sandbox registry and factory."""
from __future__ import annotations

from win_gui_agent.config import AppProfile
from win_gui_agent.sandboxes.base import NoneSandbox, SandboxProvider, TempDirSandbox
from win_gui_agent.sandboxes.extra import ConfigBackupSandbox, SqliteSandbox, prune_orphans
from win_gui_agent.sandboxes.firebird_sky import FirebirdSkySandbox
from win_gui_agent.sandboxes.windows_sandbox import WindowsSandboxProvider, check_windows_sandbox_available

__all__ = [
    "SandboxProvider",
    "NoneSandbox",
    "TempDirSandbox",
    "SqliteSandbox",
    "ConfigBackupSandbox",
    "FirebirdSkySandbox",
    "WindowsSandboxProvider",
    "check_windows_sandbox_available",
    "create_sandbox",
    "prune_orphans",
]


def create_sandbox(profile: AppProfile, session_id: str | None = None) -> SandboxProvider:
    kind = (profile.sandbox or "none").strip().lower()
    if kind in ("none", ""):
        return NoneSandbox(session_id=session_id)
    if kind == "tempdir":
        return TempDirSandbox(profile.tempdir, session_id=session_id)
    if kind == "sqlite":
        return SqliteSandbox(profile.sqlite, session_id=session_id)
    if kind in ("config_backup", "backup"):
        return ConfigBackupSandbox(profile.config_backup, session_id=session_id)
    if kind in ("firebird_sky", "sky", "firebird"):
        return FirebirdSkySandbox(profile.firebird_sky, session_id=session_id)
    if kind in ("windows_sandbox", "wsb"):
        return WindowsSandboxProvider(profile.windows_sandbox, exe_path=profile.exe_path, session_id=session_id)
    raise ValueError(
        f"Unknown sandbox type: {profile.sandbox!r}. "
        "Expected 'none', 'tempdir', 'sqlite', 'config_backup', 'firebird_sky', or 'windows_sandbox'."
    )
