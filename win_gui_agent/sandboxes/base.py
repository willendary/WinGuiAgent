# -*- coding: utf-8 -*-
"""Pluggable sandbox providers for isolated GUI test execution."""
from __future__ import annotations

from abc import ABC, abstractmethod
import pathlib
import shutil
import tempfile
import uuid
from typing import Any

from win_gui_agent.config import TempDirConfig


class SandboxProvider(ABC):
    """Abstract sandbox interface executed before launching and after stopping a target app."""

    kind: str = "base"
    session_id: str = ""
    tmp_dir: pathlib.Path | None = None

    @abstractmethod
    def prepare(self) -> dict[str, Any]:
        """Prepare isolated state and return metadata dict."""

    def launch_args(self) -> list[str]:
        """Extra CLI arguments required by this sandbox when starting the target executable."""
        return []

    def launch_env(self) -> dict[str, str]:
        """Environment variable overrides to apply when spawning the target executable."""
        return {}

    def launch_cwd(self) -> str | None:
        """Optional working directory override."""
        return None

    def run_query(self, sql: str, timeout_s: int = 30) -> dict[str, Any]:
        """Optional database query hook (implemented by DB-backed sandboxes)."""
        raise NotImplementedError(f"Sandbox '{self.kind}' does not support SQL queries.")

    @abstractmethod
    def cleanup(self) -> dict[str, Any]:
        """Remove all temporary artifacts/registry entries created by prepare()."""


class NoneSandbox(SandboxProvider):
    """Default no-op sandbox for launching or attaching to any generic executable."""

    kind = "none"

    def __init__(self, session_id: str | None = None) -> None:
        self.session_id = session_id or uuid.uuid4().hex[:10]
        self.tmp_dir = None

    def prepare(self) -> dict[str, Any]:
        return {"kind": self.kind, "session_id": self.session_id}

    def cleanup(self) -> dict[str, Any]:
        return {"kind": self.kind, "tmp_dir_exists": False}


class TempDirSandbox(SandboxProvider):
    """Generic disposable directory sandbox (copies seed files/dirs, optional APPDATA/env isolation)."""

    kind = "tempdir"

    def __init__(self, cfg: TempDirConfig, session_id: str | None = None) -> None:
        self.cfg = cfg
        self.session_id = session_id or uuid.uuid4().hex[:10]
        root = pathlib.Path(cfg.temp_root) if cfg.temp_root else (pathlib.Path(tempfile.gettempdir()) / "win_gui_agent")
        self.tmp_dir = (root / f"gui_agent_{self.session_id}").resolve()
        self.copied_items: list[str] = []

    def prepare(self) -> dict[str, Any]:
        assert self.tmp_dir is not None
        if not self.tmp_dir.name.startswith("gui_agent_"):
            raise ValueError(f"Unsafe tempdir name: {self.tmp_dir.name!r}")
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.copied_items = []

        for src_str in self.cfg.seed_files:
            src = pathlib.Path(src_str).resolve()
            if not src.is_file():
                raise FileNotFoundError(f"Seed file not found: {src}")
            dst = self.tmp_dir / src.name
            shutil.copy2(src, dst)
            self.copied_items.append(str(dst))

        for src_str in self.cfg.seed_dirs:
            src = pathlib.Path(src_str).resolve()
            if not src.is_dir():
                raise FileNotFoundError(f"Seed directory not found: {src}")
            dst = self.tmp_dir / src.name
            shutil.copytree(src, dst, dirs_exist_ok=True)
            self.copied_items.append(str(dst))

        if self.cfg.isolate_appdata:
            (self.tmp_dir / "appdata_roaming").mkdir(exist_ok=True)
            (self.tmp_dir / "appdata_local").mkdir(exist_ok=True)

        return {
            "kind": self.kind,
            "session_id": self.session_id,
            "tmp_dir": str(self.tmp_dir),
            "copied_items": list(self.copied_items),
        }

    def launch_env(self) -> dict[str, str]:
        assert self.tmp_dir is not None
        env: dict[str, str] = {"WINGUI_SANDBOX_DIR": str(self.tmp_dir)}
        if self.cfg.isolate_appdata:
            env["APPDATA"] = str(self.tmp_dir / "appdata_roaming")
            env["LOCALAPPDATA"] = str(self.tmp_dir / "appdata_local")
        for var in self.cfg.env_dir_vars:
            env[var] = str(self.tmp_dir)
        return env

    def launch_cwd(self) -> str | None:
        if self.cfg.set_cwd and self.tmp_dir:
            return str(self.tmp_dir)
        return None

    def cleanup(self) -> dict[str, Any]:
        if self.tmp_dir and self.tmp_dir.exists():
            shutil.rmtree(self.tmp_dir, ignore_errors=True)
        return {
            "kind": self.kind,
            "tmp_dir": str(self.tmp_dir) if self.tmp_dir else None,
            "tmp_dir_exists": bool(self.tmp_dir and self.tmp_dir.exists()),
        }
