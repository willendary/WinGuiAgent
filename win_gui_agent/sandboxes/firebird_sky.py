# -*- coding: utf-8 -*-
"""Optional Firebird/Sky disposable DB copy + isolated HKCU Registry sandbox plugin."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import uuid
import winreg
from typing import Any

from win_gui_agent.config import ExtraDbSpec, FirebirdSkyConfig
from win_gui_agent.sandboxes.base import SandboxProvider


def assert_disposable_path(candidate_dir: str | pathlib.Path, source_fdb: str | pathlib.Path) -> pathlib.Path:
    """Refuse operating if candidate_dir overlaps with source_fdb's directory or lacks gui_agent_ prefix."""
    cand = pathlib.Path(candidate_dir).resolve()
    src_dir = pathlib.Path(source_fdb).resolve().parent

    if cand == src_dir:
        raise ValueError(f"Unsafe sandbox path: {cand} equals source database folder {src_dir}")
    if cand in src_dir.parents:
        raise ValueError(f"Unsafe sandbox path: {cand} is a parent of source database folder {src_dir}")
    if src_dir in cand.parents:
        raise ValueError(f"Unsafe sandbox path: {cand} is inside source database folder {src_dir}")
    if not cand.name.startswith("gui_agent_"):
        raise ValueError(f"Unsafe sandbox path: directory name {cand.name!r} must start with 'gui_agent_'")
    return cand


def delete_reg_tree(hive: int, subkey: str) -> None:
    """Recursively delete a Windows Registry key tree if it exists."""
    try:
        key = winreg.OpenKey(hive, subkey, 0, winreg.KEY_ALL_ACCESS)
    except FileNotFoundError:
        return
    try:
        while True:
            try:
                child = winreg.EnumKey(key, 0)
                delete_reg_tree(hive, f"{subkey}\\{child}")
            except OSError:
                break
    finally:
        winreg.CloseKey(key)
    winreg.DeleteKey(hive, subkey)


def reg_key_exists(hive: int, subkey: str) -> bool:
    try:
        k = winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ)
        winreg.CloseKey(k)
        return True
    except FileNotFoundError:
        return False


def build_registry_values(
    tmp_dir: str | pathlib.Path,
    fb_port: int,
    fb_password: str,
    main_db_name: str,
    xml_name: str,
    extra_dbs: list[ExtraDbSpec],
) -> dict[str, str]:
    """Build HKCU Database values strictly as strings (REG_SZ) as expected by TDBTool.Load."""
    dir_with_slash = str(pathlib.Path(tmp_dir))
    if not dir_with_slash.endswith("\\"):
        dir_with_slash += "\\"

    values: dict[str, str] = {
        "ServersCount": "1",
        "ServerOS": "0",
        "ServerDB": "1",
        "DatabasePath": dir_with_slash,
        "ServerName": "127.0.0.1",
        "ServerPath": dir_with_slash,
        "ServerPassword": fb_password,
        "Port": str(int(fb_port)),
        "Database_Name_0": main_db_name,
        "XMLFileName_0": xml_name,
        "Svr_Profile_0": "0",
        "TemporaryDir": dir_with_slash,
    }
    for extra in extra_dbs:
        values[f"Database_Name_{extra.slot}"] = extra.db_name
        values[f"XMLFileName_{extra.slot}"] = extra.xml_name
        values[f"Svr_Profile_{extra.slot}"] = "0"
    return values


class FirebirdSkySandbox(SandboxProvider):
    """Manages disposable Firebird DB copies and isolated HKCU SERVER= profile."""

    kind = "firebird_sky"

    def __init__(
        self,
        cfg: FirebirdSkyConfig,
        source_fdb: str | pathlib.Path | None = None,
        session_id: str | None = None,
    ) -> None:
        self.cfg = cfg
        fdb_path = source_fdb or cfg.source_fdb
        if not fdb_path:
            raise ValueError("FirebirdSkySandbox requires 'source_fdb'.")
        self.source_fdb = pathlib.Path(fdb_path).resolve()
        if not self.source_fdb.is_file():
            raise FileNotFoundError(f"Source .fdb file not found: {self.source_fdb}")

        self.session_id = session_id or uuid.uuid4().hex[:10]
        raw_tmp = pathlib.Path(cfg.temp_root) / f"gui_agent_{self.session_id}"
        self.tmp_dir = assert_disposable_path(raw_tmp, self.source_fdb)
        self.tmp_main_fdb = self.tmp_dir / self.source_fdb.name
        self.copied_fdbs: list[pathlib.Path] = []
        self.server_profile_name = f"SkyGuiTmp_{self.session_id}"
        base_key = cfg.reg_base_key.rstrip("\\")
        self.reg_root = f"{base_key}\\{self.server_profile_name}"
        self.prepared = False

    def prepare(self) -> dict[str, Any]:
        """Copy source + auxiliary FDBs to disposable folder and create temporary HKCU profile."""
        assert self.tmp_dir is not None
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.source_fdb, self.tmp_main_fdb)
        self.copied_fdbs = [self.tmp_main_fdb]

        for extra in self.cfg.extra_dbs:
            src_extra = self.source_fdb.parent / extra.db_name
            if src_extra.is_file():
                dst_extra = self.tmp_dir / extra.db_name
                shutil.copy2(src_extra, dst_extra)
                self.copied_fdbs.append(dst_extra)

        delete_reg_tree(winreg.HKEY_CURRENT_USER, self.reg_root)
        db_key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, f"{self.reg_root}\\Database")
        try:
            reg_vals = build_registry_values(
                tmp_dir=self.tmp_dir,
                fb_port=self.cfg.fb_port,
                fb_password=self.cfg.fb_password,
                main_db_name=self.tmp_main_fdb.name,
                xml_name=self.cfg.xml_name,
                extra_dbs=self.cfg.extra_dbs,
            )
            for name, val in reg_vals.items():
                winreg.SetValueEx(db_key, name, 0, winreg.REG_SZ, val)
        finally:
            winreg.CloseKey(db_key)

        self.prepared = True
        return {
            "kind": self.kind,
            "session_id": self.session_id,
            "server_profile": self.server_profile_name,
            "reg_root": self.reg_root,
            "tmp_dir": str(self.tmp_dir),
            "copied_fdbs": [str(p) for p in self.copied_fdbs],
        }

    def launch_args(self) -> list[str]:
        return [f"SERVER={self.server_profile_name}"]

    def run_query(self, sql: str, timeout_s: int = 30) -> dict[str, Any]:
        """Execute a SQL statement via isql against the disposable copy of the database."""
        assert self.tmp_dir is not None
        if not self.tmp_main_fdb.is_file():
            raise RuntimeError("Disposable Firebird database copy is not active.")
        assert_disposable_path(self.tmp_dir, self.source_fdb)

        sql_clean = sql.strip()
        if not sql_clean.endswith(";"):
            sql_clean += ";"
        script = f"SET HEADING ON;\n{sql_clean}\nEXIT;\n"
        q_file = self.tmp_dir / f"_agent_query_{uuid.uuid4().hex[:6]}.sql"
        q_file.write_text(script, encoding="cp1252", errors="replace")
        try:
            cmd = [
                str(self.cfg.isql_path),
                "-q",
                "-i",
                str(q_file),
                f"localhost/{self.cfg.fb_port}:{self.tmp_main_fdb}",
            ]
            sub_env = os.environ.copy()
            sub_env["ISC_USER"] = str(self.cfg.fb_user)
            sub_env["ISC_PASSWORD"] = str(self.cfg.fb_password)
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="latin-1",
                errors="replace",
                env=sub_env,
                timeout=timeout_s,
            )
            return {
                "returncode": proc.returncode,
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
                "target_fdb": str(self.tmp_main_fdb),
            }
        finally:
            q_file.unlink(missing_ok=True)

    def cleanup(self) -> dict[str, Any]:
        """Delete temp registry tree, shut down Firebird handles, and remove tmp_dir."""
        assert self.tmp_dir is not None
        delete_reg_tree(winreg.HKEY_CURRENT_USER, self.reg_root)

        gfix_results = []
        for fdb in self.copied_fdbs:
            if fdb.exists() and pathlib.Path(self.cfg.gfix_path).is_file():
                r = subprocess.run(
                    [
                        str(self.cfg.gfix_path),
                        "-user",
                        self.cfg.fb_user,
                        "-password",
                        self.cfg.fb_password,
                        "-shut",
                        "full",
                        "-force",
                        "0",
                        f"localhost/{self.cfg.fb_port}:{fdb}",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                gfix_results.append({"fdb": fdb.name, "rc": r.returncode})

        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        return {
            "kind": self.kind,
            "tmp_dir": str(self.tmp_dir),
            "tmp_dir_exists": self.tmp_dir.exists(),
            "reg_root": self.reg_root,
            "reg_key_exists": reg_key_exists(winreg.HKEY_CURRENT_USER, self.reg_root),
            "gfix": gfix_results,
        }
