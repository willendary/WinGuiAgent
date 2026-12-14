# -*- coding: utf-8 -*-
"""Generic configuration and profile dataclasses for WinGuiAgent."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import pathlib
from typing import Any


@dataclass
class ExtraDbSpec:
    """Additional auxiliary database entry for Firebird/Sky sandbox (e.g. slot 10 = auditoria.fdb)."""

    slot: int
    db_name: str
    xml_name: str = ""


@dataclass
class FirebirdSkyConfig:
    """Optional configuration for the Firebird/Sky isolated Registry + disposable FDB sandbox."""

    source_fdb: str = ""
    reg_base_key: str = r"Software\SkyInformatica\FinanceiroDX\BancoDados"
    xml_name: str = "financeiro.xml"
    extra_dbs: list[ExtraDbSpec] = field(
        default_factory=lambda: [ExtraDbSpec(slot=10, db_name="auditoria.fdb", xml_name="auditoria.xml")]
    )
    fb_port: int = 3050
    isql_path: str = r"C:\HQbird\Firebird25\bin\isql.exe"
    gfix_path: str = r"C:\HQbird\Firebird25\bin\gfix.exe"
    fb_user: str = "SYSDBA"
    fb_password: str = "masterkey"
    temp_root: str = r"D:\temp_skydbval"


@dataclass
class TempDirConfig:
    """Configuration for generic isolated temporary directory sandbox."""

    temp_root: str = ""
    seed_files: list[str] = field(default_factory=list)
    seed_dirs: list[str] = field(default_factory=list)
    set_cwd: bool = False
    isolate_appdata: bool = False
    env_dir_vars: list[str] = field(default_factory=list)


@dataclass
class SqliteSandboxConfig:
    """Configuration for disposable SQLite database sandbox."""

    source_db: str = ""
    extra_dbs: list[str] = field(default_factory=list)
    temp_root: str = ""
    env_var: str = "WINGUI_SQLITE_DB"
    pass_db_arg: bool = False


@dataclass
class ConfigBackupConfig:
    """Configuration for atomic backup/restore sandbox of user config files and HKCU registry keys."""

    files: list[str] = field(default_factory=list)
    reg_keys: list[str] = field(default_factory=list)
    temp_root: str = ""


@dataclass
class AppProfile:
    """Generic profile describing how to launch and test any Windows executable."""

    name: str = "generic"
    exe_path: str = ""
    args: list[str] = field(default_factory=list)
    cwd: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    sandbox: str = "none"  # "none" | "tempdir" | "sqlite" | "config_backup" | "firebird_sky"
    input_mode: str = "auto"  # "auto" | "background" | "uia" | "foreground"
    auto_wait_s: float = 0.0
    ignore_window_classes: list[str] = field(default_factory=lambda: ["TfmSplash", "prgrAlertWndClass"])
    firebird_sky: FirebirdSkyConfig = field(default_factory=FirebirdSkyConfig)
    tempdir: TempDirConfig = field(default_factory=TempDirConfig)
    sqlite: SqliteSandboxConfig = field(default_factory=SqliteSandboxConfig)
    config_backup: ConfigBackupConfig = field(default_factory=ConfigBackupConfig)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppProfile":
        is_legacy_sky = any(k in data for k in ("reg_base_key", "fb_port", "isql_path", "gfix_path", "extra_dbs"))
        sandbox_kind = str(data.get("sandbox") or ("firebird_sky" if is_legacy_sky else "none"))

        fb_raw = data.get("firebird_sky") if isinstance(data.get("firebird_sky"), dict) else (data if is_legacy_sky else {})
        extras: list[ExtraDbSpec] = []
        raw_extras = fb_raw.get("extra_dbs")
        if isinstance(raw_extras, dict):
            for k, v in raw_extras.items():
                extras.append(ExtraDbSpec(slot=int(k), db_name=v["db_name"], xml_name=v.get("xml_name", "")))
        elif isinstance(raw_extras, list):
            for item in raw_extras:
                extras.append(
                    ExtraDbSpec(slot=int(item["slot"]), db_name=item["db_name"], xml_name=item.get("xml_name", ""))
                )
        else:
            extras = [ExtraDbSpec(slot=10, db_name="auditoria.fdb", xml_name="auditoria.xml")]

        fb_cfg = FirebirdSkyConfig(
            source_fdb=str(fb_raw.get("source_fdb", "")),
            reg_base_key=str(fb_raw.get("reg_base_key", FirebirdSkyConfig.reg_base_key)),
            xml_name=str(fb_raw.get("xml_name", FirebirdSkyConfig.xml_name)),
            extra_dbs=extras,
            fb_port=int(fb_raw.get("fb_port", 3050)),
            isql_path=str(fb_raw.get("isql_path", FirebirdSkyConfig.isql_path)),
            gfix_path=str(fb_raw.get("gfix_path", FirebirdSkyConfig.gfix_path)),
            fb_user=str(fb_raw.get("fb_user", "SYSDBA")),
            fb_password=str(fb_raw.get("fb_password", "masterkey")),
            temp_root=str(fb_raw.get("temp_root", FirebirdSkyConfig.temp_root)),
        )

        td_raw = data.get("tempdir") if isinstance(data.get("tempdir"), dict) else {}
        td_cfg = TempDirConfig(
            temp_root=str(td_raw.get("temp_root", "")),
            seed_files=[str(p) for p in td_raw.get("seed_files", [])],
            seed_dirs=[str(p) for p in td_raw.get("seed_dirs", [])],
            set_cwd=bool(td_raw.get("set_cwd", False)),
            isolate_appdata=bool(td_raw.get("isolate_appdata", False)),
            env_dir_vars=[str(v) for v in td_raw.get("env_dir_vars", [])],
        )

        sq_raw = data.get("sqlite") if isinstance(data.get("sqlite"), dict) else {}
        sq_cfg = SqliteSandboxConfig(
            source_db=str(sq_raw.get("source_db", "")),
            extra_dbs=[str(p) for p in sq_raw.get("extra_dbs", [])],
            temp_root=str(sq_raw.get("temp_root", "")),
            env_var=str(sq_raw.get("env_var", "WINGUI_SQLITE_DB")),
            pass_db_arg=bool(sq_raw.get("pass_db_arg", False)),
        )

        cb_raw = data.get("config_backup") if isinstance(data.get("config_backup"), dict) else {}
        cb_cfg = ConfigBackupConfig(
            files=[str(p) for p in cb_raw.get("files", [])],
            reg_keys=[str(k) for k in cb_raw.get("reg_keys", [])],
            temp_root=str(cb_raw.get("temp_root", "")),
        )

        return cls(
            name=str(data.get("name", "generic")),
            exe_path=str(data.get("exe_path", "")),
            args=[str(a) for a in data.get("args", [])],
            cwd=str(data["cwd"]) if data.get("cwd") else None,
            env={str(k): str(v) for k, v in (data.get("env") or {}).items()},
            sandbox=sandbox_kind,
            input_mode=str(data.get("input_mode", "auto")),
            auto_wait_s=float(data.get("auto_wait_s", 0.0)),
            ignore_window_classes=[
                str(c) for c in data.get("ignore_window_classes", ["TfmSplash", "prgrAlertWndClass"])
            ],
            firebird_sky=fb_cfg,
            tempdir=td_cfg,
            sqlite=sq_cfg,
            config_backup=cb_cfg,
        )

    @classmethod
    def from_json(cls, path: str | pathlib.Path) -> "AppProfile":
        data: dict[str, Any] = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(data)
