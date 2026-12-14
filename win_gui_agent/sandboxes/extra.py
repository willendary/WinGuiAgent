# -*- coding: utf-8 -*-
"""Additional generic sandboxes (SqliteSandbox, ConfigBackupSandbox) and orphan sandbox sweeper (prune_orphans)."""
from __future__ import annotations

import pathlib
import shutil
import sqlite3
import tempfile
import time
import uuid
import winreg
from typing import Any

from win_gui_agent.config import ConfigBackupConfig, SqliteSandboxConfig
from win_gui_agent.sandboxes.base import SandboxProvider
from win_gui_agent.sandboxes.firebird_sky import assert_disposable_path, delete_reg_tree


class SqliteSandbox(SandboxProvider):
    """Disposable SQLite database copy sandbox with built-in SQL query verification (zero external deps)."""

    kind = "sqlite"

    def __init__(self, cfg: SqliteSandboxConfig, session_id: str | None = None) -> None:
        self.cfg = cfg
        if not cfg.source_db:
            raise ValueError("SqliteSandbox requires 'source_db'.")
        self.source_db = pathlib.Path(cfg.source_db).resolve()
        if not self.source_db.is_file():
            raise FileNotFoundError(f"Arquivo SQLite de origem nao encontrado: {self.source_db}")
        self.session_id = session_id or uuid.uuid4().hex[:10]
        root = pathlib.Path(cfg.temp_root) if cfg.temp_root else (pathlib.Path(tempfile.gettempdir()) / "win_gui_agent")
        self.tmp_dir = assert_disposable_path(root / f"gui_agent_{self.session_id}", self.source_db)
        self.tmp_db = self.tmp_dir / self.source_db.name
        self.copied_files: list[str] = []

    def prepare(self) -> dict[str, Any]:
        assert self.tmp_dir is not None
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.source_db, self.tmp_db)
        self.copied_files = [str(self.tmp_db)]
        # Copy WAL/SHM sidecars if present
        for suffix in ("-wal", "-shm"):
            side = pathlib.Path(str(self.source_db) + suffix)
            if side.is_file():
                dst = pathlib.Path(str(self.tmp_db) + suffix)
                shutil.copy2(side, dst)
                self.copied_files.append(str(dst))
        for extra in self.cfg.extra_dbs:
            src = pathlib.Path(extra).resolve()
            if src.is_file():
                dst = self.tmp_dir / src.name
                shutil.copy2(src, dst)
                self.copied_files.append(str(dst))
        return {
            "kind": self.kind,
            "session_id": self.session_id,
            "tmp_dir": str(self.tmp_dir),
            "tmp_db": str(self.tmp_db),
            "copied_files": list(self.copied_files),
        }

    def launch_args(self) -> list[str]:
        return [str(self.tmp_db)] if self.cfg.pass_db_arg else []

    def launch_env(self) -> dict[str, str]:
        return {
            "WINGUI_SANDBOX_DIR": str(self.tmp_dir),
            self.cfg.env_var or "WINGUI_SQLITE_DB": str(self.tmp_db),
        }

    def run_query(self, sql: str, timeout_s: int = 30) -> dict[str, Any]:
        assert self.tmp_dir is not None
        if not self.tmp_db.is_file():
            raise RuntimeError("Copia temporaria do banco SQLite nao esta ativa.")
        assert_disposable_path(self.tmp_dir, self.source_db)
        conn = sqlite3.connect(str(self.tmp_db), timeout=timeout_s)
        try:
            cur = conn.cursor()
            cur.execute(sql)
            if cur.description:
                cols = [d[0] for d in cur.description]
                rows = [list(r) for r in cur.fetchall()]
                return {"returncode": 0, "columns": cols, "rows": rows, "rowcount": len(rows), "target_db": str(self.tmp_db)}
            conn.commit()
            return {"returncode": 0, "columns": [], "rows": [], "rowcount": cur.rowcount, "target_db": str(self.tmp_db)}
        finally:
            conn.close()

    def cleanup(self) -> dict[str, Any]:
        if self.tmp_dir and self.tmp_dir.exists():
            shutil.rmtree(self.tmp_dir, ignore_errors=True)
        return {
            "kind": self.kind,
            "tmp_dir": str(self.tmp_dir) if self.tmp_dir else None,
            "tmp_dir_exists": bool(self.tmp_dir and self.tmp_dir.exists()),
        }


def _snapshot_reg_tree(hive: int, subkey: str) -> dict[str, Any] | None:
    """Capture a complete recursive snapshot of an HKCU registry key (values + subkeys)."""
    try:
        key = winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ)
    except FileNotFoundError:
        return None
    values: list[tuple[str, Any, int]] = []
    subkeys: dict[str, Any] = {}
    try:
        i = 0
        while True:
            try:
                name, val, rtype = winreg.EnumValue(key, i)
                values.append((name, val, rtype))
                i += 1
            except OSError:
                break
        j = 0
        while True:
            try:
                child = winreg.EnumKey(key, j)
                subkeys[child] = _snapshot_reg_tree(hive, f"{subkey}\\{child}")
                j += 1
            except OSError:
                break
    finally:
        winreg.CloseKey(key)
    return {"values": values, "subkeys": subkeys}


def _restore_reg_tree(hive: int, subkey: str, snap: dict[str, Any] | None) -> None:
    delete_reg_tree(hive, subkey)
    if snap is None:
        return
    key = winreg.CreateKey(hive, subkey)
    try:
        for name, val, rtype in snap.get("values", []):
            winreg.SetValueEx(key, name, 0, rtype, val)
    finally:
        winreg.CloseKey(key)
    for child, csnap in (snap.get("subkeys") or {}).items():
        _restore_reg_tree(hive, f"{subkey}\\{child}", csnap)


class ConfigBackupSandbox(SandboxProvider):
    """Backs up arbitrary user config files (.ini/.json/.xml) and HKCU registry keys, restoring them atomically on cleanup."""

    kind = "config_backup"

    def __init__(self, cfg: ConfigBackupConfig, session_id: str | None = None) -> None:
        self.cfg = cfg
        self.session_id = session_id or uuid.uuid4().hex[:10]
        root = pathlib.Path(cfg.temp_root) if cfg.temp_root else (pathlib.Path(tempfile.gettempdir()) / "win_gui_agent")
        self.tmp_dir = (root / f"gui_agent_{self.session_id}").resolve()
        self._file_backups: list[tuple[pathlib.Path, pathlib.Path | None]] = []
        self._reg_backups: dict[str, dict[str, Any] | None] = {}

    def prepare(self) -> dict[str, Any]:
        assert self.tmp_dir is not None
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self._file_backups = []
        self._reg_backups = {}

        for idx, fstr in enumerate(self.cfg.files):
            target = pathlib.Path(fstr).resolve()
            if target.is_file():
                bkp = self.tmp_dir / f"bkp_{idx}_{target.name}"
                shutil.copy2(target, bkp)
                self._file_backups.append((target, bkp))
            else:
                self._file_backups.append((target, None))

        for rkey in self.cfg.reg_keys:
            clean_key = rkey.strip().lstrip("\\")
            if clean_key:
                self._reg_backups[clean_key] = _snapshot_reg_tree(winreg.HKEY_CURRENT_USER, clean_key)

        return {
            "kind": self.kind,
            "session_id": self.session_id,
            "tmp_dir": str(self.tmp_dir),
            "backed_up_files": [str(t) for t, _ in self._file_backups],
            "backed_up_reg_keys": list(self._reg_backups.keys()),
        }

    def cleanup(self) -> dict[str, Any]:
        restored_files: list[str] = []
        for target, bkp in self._file_backups:
            if bkp is not None and bkp.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(bkp, target)
                restored_files.append(str(target))
            elif bkp is None and target.is_file():
                target.unlink(missing_ok=True)
                restored_files.append(f"removed:{target}")

        restored_regs: list[str] = []
        for rkey, snap in self._reg_backups.items():
            _restore_reg_tree(winreg.HKEY_CURRENT_USER, rkey, snap)
            restored_regs.append(rkey)

        if self.tmp_dir and self.tmp_dir.exists():
            shutil.rmtree(self.tmp_dir, ignore_errors=True)
        return {
            "kind": self.kind,
            "restored_files": restored_files,
            "restored_reg_keys": restored_regs,
            "tmp_dir_exists": bool(self.tmp_dir and self.tmp_dir.exists()),
        }


def prune_orphans(
    roots: list[str | pathlib.Path] | None = None,
    max_age_hours: float = 2.0,
    active_dirs: set[str] | None = None,
    reg_base_keys: list[str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Sweep stale disposable `gui_agent_*` folders and orphaned `SkyGuiTmp_*` HKCU keys left by abrupt crashes."""
    scan_roots = [pathlib.Path(r) for r in roots] if roots else [
        pathlib.Path(tempfile.gettempdir()) / "win_gui_agent",
        pathlib.Path(r"D:\temp_skydbval"),
    ]
    protected = {str(pathlib.Path(d).resolve()).lower() for d in (active_dirs or set()) if d}
    cutoff = time.time() - max(0.0, float(max_age_hours)) * 3600.0

    removed_dirs: list[str] = []
    skipped_dirs: list[str] = []
    for root in scan_roots:
        if not root.is_dir():
            continue
        for child in root.iterdir():
            if not child.is_dir() or not child.name.startswith("gui_agent_"):
                continue
            resolved = str(child.resolve()).lower()
            if resolved in protected:
                skipped_dirs.append(str(child))
                continue
            try:
                if child.stat().st_mtime > cutoff:
                    skipped_dirs.append(str(child))
                    continue
                if not dry_run:
                    shutil.rmtree(child)
                removed_dirs.append(str(child))
            except Exception:  # noqa: BLE001
                skipped_dirs.append(str(child))

    removed_regs: list[str] = []
    for base in reg_base_keys or []:
        clean_base = base.strip().rstrip("\\")
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, clean_base, 0, winreg.KEY_READ)
        except FileNotFoundError:
            continue
        candidates: list[str] = []
        try:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                    if sub.startswith("SkyGuiTmp_"):
                        candidates.append(f"{clean_base}\\{sub}")
                    i += 1
                except OSError:
                    break
        finally:
            winreg.CloseKey(k)
        for sub_full in candidates:
            try:
                if not dry_run:
                    delete_reg_tree(winreg.HKEY_CURRENT_USER, sub_full)
                removed_regs.append(sub_full)
            except Exception:  # noqa: BLE001
                pass

    return {
        "dry_run": bool(dry_run),
        "removed_dirs": removed_dirs,
        "skipped_dirs": skipped_dirs,
        "removed_reg_keys": removed_regs,
        "removed_count": len(removed_dirs) + len(removed_regs),
    }
