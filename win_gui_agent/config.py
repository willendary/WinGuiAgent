# -*- coding: utf-8 -*-
"""Generic configuration and profile dataclasses for WinGuiAgent."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import pathlib
import tempfile
import tomllib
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
class WindowsSandboxConfig:
    """Configuration for Windows Sandbox (.wsb) full-isolation execution with remote WinGuiAgent daemon."""

    vgpu: str = "Default"  # "Default" | "Enable" | "Disable"
    networking: str = "Enable"  # "Enable" | "Disable"
    memory_mb: int = 4096
    clipboard_redirection: str = "Disable"  # "Default" | "Disable"
    audio_input: str = "Disable"  # "Default" | "Disable"
    printer_redirection: str = "Disable"  # "Default" | "Disable"
    mapped_folders: list[dict[str, Any]] = field(default_factory=list)
    port: int = 18765
    wait_ready_s: float = 90.0
    python_host_dir: str = ""
    temp_root: str = ""
    sandbox_app_exe: str = ""  # Optional override path inside Sandbox when mapped


@dataclass
class AppProfile:
    """Generic profile describing how to launch and test any Windows executable."""

    name: str = "generic"
    exe_path: str = ""
    args: list[str] = field(default_factory=list)
    cwd: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    sandbox: str = "none"  # "none" | "tempdir" | "sqlite" | "config_backup" | "firebird_sky" | "windows_sandbox"
    input_mode: str = "auto"  # "auto" | "background" | "uia" | "foreground"
    no_steal: bool = True
    auto_wait_s: float = 0.0
    ignore_window_classes: list[str] = field(default_factory=lambda: ["TfmSplash", "prgrAlertWndClass"])
    firebird_sky: FirebirdSkyConfig = field(default_factory=FirebirdSkyConfig)
    tempdir: TempDirConfig = field(default_factory=TempDirConfig)
    sqlite: SqliteSandboxConfig = field(default_factory=SqliteSandboxConfig)
    config_backup: ConfigBackupConfig = field(default_factory=ConfigBackupConfig)
    windows_sandbox: WindowsSandboxConfig = field(default_factory=WindowsSandboxConfig)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppProfile":
        is_legacy_sky = any(k in data for k in ("reg_base_key", "fb_port", "isql_path", "gfix_path", "extra_dbs"))
        sandbox_kind = str(data.get("sandbox") or ("firebird_sky" if is_legacy_sky else "none"))

        fb_sec = data.get("firebird_sky")
        fb_raw: dict[str, Any] = fb_sec if isinstance(fb_sec, dict) else (data if is_legacy_sky else {})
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

        td_sec = data.get("tempdir")
        td_raw: dict[str, Any] = td_sec if isinstance(td_sec, dict) else {}
        td_cfg = TempDirConfig(
            temp_root=str(td_raw.get("temp_root", "")),
            seed_files=[str(p) for p in td_raw.get("seed_files", [])],
            seed_dirs=[str(p) for p in td_raw.get("seed_dirs", [])],
            set_cwd=bool(td_raw.get("set_cwd", False)),
            isolate_appdata=bool(td_raw.get("isolate_appdata", False)),
            env_dir_vars=[str(v) for v in td_raw.get("env_dir_vars", [])],
        )

        sq_sec = data.get("sqlite")
        sq_raw: dict[str, Any] = sq_sec if isinstance(sq_sec, dict) else {}
        sq_cfg = SqliteSandboxConfig(
            source_db=str(sq_raw.get("source_db", "")),
            extra_dbs=[str(p) for p in sq_raw.get("extra_dbs", [])],
            temp_root=str(sq_raw.get("temp_root", "")),
            env_var=str(sq_raw.get("env_var", "WINGUI_SQLITE_DB")),
            pass_db_arg=bool(sq_raw.get("pass_db_arg", False)),
        )

        cb_sec = data.get("config_backup")
        cb_raw: dict[str, Any] = cb_sec if isinstance(cb_sec, dict) else {}
        cb_cfg = ConfigBackupConfig(
            files=[str(p) for p in cb_raw.get("files", [])],
            reg_keys=[str(k) for k in cb_raw.get("reg_keys", [])],
            temp_root=str(cb_raw.get("temp_root", "")),
        )

        wsb_sec = data.get("windows_sandbox")
        wsb_raw: dict[str, Any] = wsb_sec if isinstance(wsb_sec, dict) else {}
        wsb_folders_raw = wsb_raw.get("mapped_folders")
        wsb_folders: list[dict[str, Any]] = [
            dict(item) for item in wsb_folders_raw if isinstance(item, dict)
        ] if isinstance(wsb_folders_raw, list) else []
        wsb_cfg = WindowsSandboxConfig(
            vgpu=str(wsb_raw.get("vgpu", "Default")),
            networking=str(wsb_raw.get("networking", "Enable")),
            memory_mb=int(wsb_raw.get("memory_mb", 4096)),
            clipboard_redirection=str(wsb_raw.get("clipboard_redirection", "Disable")),
            audio_input=str(wsb_raw.get("audio_input", "Disable")),
            printer_redirection=str(wsb_raw.get("printer_redirection", "Disable")),
            mapped_folders=wsb_folders,
            port=int(wsb_raw.get("port", 18765)),
            wait_ready_s=float(wsb_raw.get("wait_ready_s", 90.0)),
            python_host_dir=str(wsb_raw.get("python_host_dir", "")),
            temp_root=str(wsb_raw.get("temp_root", "")),
            sandbox_app_exe=str(wsb_raw.get("sandbox_app_exe", "")),
        )

        return cls(
            name=str(data.get("name", "generic")),
            exe_path=str(data.get("exe_path", "")),
            args=[str(a) for a in data.get("args", [])],
            cwd=str(data["cwd"]) if data.get("cwd") else None,
            env={str(k): str(v) for k, v in (data.get("env") or {}).items()},
            sandbox=sandbox_kind,
            input_mode=str(data.get("input_mode", "auto")),
            no_steal=bool(data.get("no_steal", True)),
            auto_wait_s=float(data.get("auto_wait_s", 0.0)),
            ignore_window_classes=[
                str(c) for c in data.get("ignore_window_classes", ["TfmSplash", "prgrAlertWndClass"])
            ],
            firebird_sky=fb_cfg,
            tempdir=td_cfg,
            sqlite=sq_cfg,
            config_backup=cb_cfg,
            windows_sandbox=wsb_cfg,
        )

    @classmethod
    def from_json(cls, path: str | pathlib.Path) -> "AppProfile":
        data: dict[str, Any] = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(data)


def _parse_bool_env(val: str | None, default: bool) -> bool:
    if val is None or not val.strip():
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class WinGuiSettings:
    """Centralized platform settings with clear precedence: CLI > env WINGUI_* > config file > defaults."""

    host: str = "127.0.0.1"
    port: int = 18765
    out_dir: str = ""
    temp_root: str = field(default_factory=lambda: str(pathlib.Path(tempfile.gettempdir()) / "win_gui_agent"))
    auth_token: str = ""
    security_mode: str = "interactive"  # "read_only" | "test_sandbox" | "interactive" | "admin"
    auto_wait_s: float = 0.0
    max_sessions: int = 16
    max_body_bytes: int = 2 * 1024 * 1024
    ocr_timeout_s: float = 15.0
    wgc_timeout_s: float = 8.0
    log_level: str = "INFO"
    log_json: bool = True
    redact_passwords_in_images: bool = False
    no_steal: bool = True
    isolated_desktop: bool = False
    live_preview: bool = False
    live_preview_open: str = "none"  # "none" | "pip" | "browser"
    live_fps: float = 4.0
    daemon_url: str = ""
    allowed_write_roots: list[str] = field(default_factory=list)
    allowed_executables: list[str] = field(default_factory=list)
    config_source: str = "defaults"

    @classmethod
    def load(
        cls,
        config_path: str | pathlib.Path | None = None,
        cli_overrides: dict[str, Any] | None = None,
        env: dict[str, str] | None = None,
    ) -> "WinGuiSettings":
        env_map = env if env is not None else os.environ
        file_data: dict[str, Any] = {}
        src = "defaults"

        candidate: pathlib.Path | None = None
        if config_path:
            candidate = pathlib.Path(config_path)
        elif env_map.get("WINGUI_CONFIG"):
            candidate = pathlib.Path(env_map["WINGUI_CONFIG"])
        else:
            for fname in ("win-gui-agent.toml", "win-gui-agent.json"):
                p = pathlib.Path.cwd() / fname
                if p.is_file():
                    candidate = p
                    break

        if candidate is not None and candidate.is_file():
            src = str(candidate.resolve())
            if candidate.suffix.lower() == ".toml":
                raw = tomllib.loads(candidate.read_text(encoding="utf-8"))
            else:
                raw = json.loads(candidate.read_text(encoding="utf-8"))
            sec = raw.get("win_gui_agent") if isinstance(raw, dict) else None
            if isinstance(sec, dict):
                file_data = dict(sec)
            elif isinstance(raw, dict):
                file_data = dict(raw)

        s = cls(config_source=src)
        for key in (
            "host",
            "port",
            "out_dir",
            "temp_root",
            "auth_token",
            "security_mode",
            "auto_wait_s",
            "max_sessions",
            "max_body_bytes",
            "ocr_timeout_s",
            "wgc_timeout_s",
            "log_level",
            "log_json",
            "redact_passwords_in_images",
            "no_steal",
            "isolated_desktop",
            "live_preview",
            "live_preview_open",
            "live_fps",
            "daemon_url",
            "allowed_write_roots",
            "allowed_executables",
        ):
            if key in file_data and file_data[key] is not None:
                setattr(s, key, file_data[key])

        if env_map.get("WINGUI_HOST"):
            s.host = env_map["WINGUI_HOST"].strip()
        if env_map.get("WINGUI_PORT"):
            s.port = int(env_map["WINGUI_PORT"])
        if env_map.get("WINGUI_OUT_DIR"):
            s.out_dir = env_map["WINGUI_OUT_DIR"].strip()
        if env_map.get("WINGUI_TEMP_ROOT"):
            s.temp_root = env_map["WINGUI_TEMP_ROOT"].strip()
        if env_map.get("WINGUI_AUTH_TOKEN"):
            s.auth_token = env_map["WINGUI_AUTH_TOKEN"].strip()
        if env_map.get("WINGUI_SECURITY_MODE"):
            s.security_mode = env_map["WINGUI_SECURITY_MODE"].strip().lower()
        if env_map.get("WINGUI_AUTO_WAIT_S"):
            s.auto_wait_s = float(env_map["WINGUI_AUTO_WAIT_S"])
        if env_map.get("WINGUI_MAX_SESSIONS"):
            s.max_sessions = int(env_map["WINGUI_MAX_SESSIONS"])
        if env_map.get("WINGUI_MAX_BODY_BYTES"):
            s.max_body_bytes = int(env_map["WINGUI_MAX_BODY_BYTES"])
        if env_map.get("WINGUI_OCR_TIMEOUT_S"):
            s.ocr_timeout_s = float(env_map["WINGUI_OCR_TIMEOUT_S"])
        if env_map.get("WINGUI_WGC_TIMEOUT_S"):
            s.wgc_timeout_s = float(env_map["WINGUI_WGC_TIMEOUT_S"])
        if env_map.get("WINGUI_LOG_LEVEL"):
            s.log_level = env_map["WINGUI_LOG_LEVEL"].strip().upper()
        if "WINGUI_LOG_JSON" in env_map:
            s.log_json = _parse_bool_env(env_map.get("WINGUI_LOG_JSON"), s.log_json)
        if "WINGUI_REDACT_PASSWORDS" in env_map:
            s.redact_passwords_in_images = _parse_bool_env(
                env_map.get("WINGUI_REDACT_PASSWORDS"), s.redact_passwords_in_images
            )
        if "WINGUI_NO_STEAL" in env_map:
            s.no_steal = _parse_bool_env(env_map.get("WINGUI_NO_STEAL"), s.no_steal)
        if "WINGUI_ISOLATED_DESKTOP" in env_map:
            s.isolated_desktop = _parse_bool_env(env_map.get("WINGUI_ISOLATED_DESKTOP"), s.isolated_desktop)
        if "WINGUI_LIVE_PREVIEW" in env_map:
            s.live_preview = _parse_bool_env(env_map.get("WINGUI_LIVE_PREVIEW"), s.live_preview)
        if env_map.get("WINGUI_LIVE_PREVIEW_OPEN"):
            s.live_preview_open = env_map["WINGUI_LIVE_PREVIEW_OPEN"].strip().lower()
        if env_map.get("WINGUI_LIVE_FPS"):
            s.live_fps = float(env_map["WINGUI_LIVE_FPS"])
        if env_map.get("WINGUI_DAEMON_URL"):
            s.daemon_url = env_map["WINGUI_DAEMON_URL"].strip().rstrip("/")
        if env_map.get("WINGUI_ALLOWED_WRITE_ROOTS"):
            s.allowed_write_roots = [
                x.strip() for x in env_map["WINGUI_ALLOWED_WRITE_ROOTS"].split(os.pathsep) if x.strip()
            ]
        if env_map.get("WINGUI_ALLOWED_EXECUTABLES"):
            s.allowed_executables = [
                x.strip() for x in env_map["WINGUI_ALLOWED_EXECUTABLES"].split(os.pathsep) if x.strip()
            ]

        for key, val in (cli_overrides or {}).items():
            if val is not None and hasattr(s, key):
                setattr(s, key, val)

        s.port = int(s.port)
        s.max_sessions = max(1, int(s.max_sessions))
        s.max_body_bytes = max(1024, int(s.max_body_bytes))
        s.auto_wait_s = max(0.0, float(s.auto_wait_s))
        return s
