# -*- coding: utf-8 -*-
"""Zero-side-effect environment diagnostics (`wga doctor`) for Windows GUI automation readiness."""
from __future__ import annotations

import importlib
import importlib.metadata
import os
import pathlib
import platform
import shutil
import socket
import subprocess
import sys
from typing import Any

from win_gui_agent import __version__
from win_gui_agent.desktop import IsolatedDesktop
from win_gui_agent.diagnostics import is_process_elevated
from win_gui_agent.win32_backend import ensure_dpi_awareness


def _check_pkg(import_name: str, dist_name: str | None = None) -> tuple[bool, str | None]:
    try:
        importlib.import_module(import_name)
    except Exception:  # noqa: BLE001
        return False, None
    try:
        return True, importlib.metadata.version(dist_name or import_name)
    except Exception:  # noqa: BLE001
        return True, "installed"


def _probe_winrt_capabilities() -> dict[str, Any]:
    ps = (
        "$ErrorActionPreference='SilentlyContinue';"
        "[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]|Out-Null;"
        "[Windows.Graphics.Capture.GraphicsCaptureSession, Windows.Graphics.Capture, ContentType=WindowsRuntime]|Out-Null;"
        "$langs = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag });"
        "$wgc = [Windows.Graphics.Capture.GraphicsCaptureSession]::IsSupported();"
        "@{ocr_langs=$langs; wgc_supported=[bool]$wgc} | ConvertTo-Json -Compress"
    )
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6.0,
        )
        if p.returncode == 0 and p.stdout.strip():
            import json

            data = json.loads(p.stdout.strip().splitlines()[-1])
            langs = data.get("ocr_langs") or []
            if isinstance(langs, str):
                langs = [langs]
            return {"ok": True, "ocr_langs": langs, "wgc_supported": bool(data.get("wgc_supported", False))}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "ocr_langs": [], "wgc_supported": False}
    return {"ok": False, "ocr_langs": [], "wgc_supported": False}


def _check_port_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, int(port))) != 0


def _detect_mcp_registrations() -> dict[str, str]:
    """Read-only presence check for `win-gui-agent` key in common AI client configs (never reads/exposes secrets)."""
    home = pathlib.Path.home()
    candidates = {
        "antigravity": home / ".gemini" / "config" / "mcp_config.json",
        "opencode": home / ".config" / "opencode" / "opencode.jsonc",
        "claude_desktop": pathlib.Path(os.environ.get("APPDATA", str(home))) / "Claude" / "claude_desktop_config.json",
        "cursor": home / ".cursor" / "mcp.json",
    }
    status: dict[str, str] = {}
    for client_name, path in candidates.items():
        if not path.is_file():
            status[client_name] = "not_found"
            continue
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
            status[client_name] = "registered" if "win-gui-agent" in raw else "config_present_unregistered"
        except OSError:
            status[client_name] = "unreadable"
    return status


def run_doctor(*, port: int = 18765, check_winrt: bool = True) -> dict[str, Any]:
    """Run all read-only environment readiness checks and return structured status + remediation hints."""
    checks: list[dict[str, Any]] = []

    def _add(name: str, status: str, summary: str, *, details: Any = None, remediation: str | None = None) -> None:
        item: dict[str, Any] = {"name": name, "status": status, "summary": summary}
        if details is not None:
            item["details"] = details
        if remediation:
            item["remediation"] = remediation
        checks.append(item)

    # 1. OS / Windows Build
    is_win = sys.platform == "win32"
    if is_win:
        wv = sys.getwindowsversion()
        _add(
            "os_windows",
            "pass",
            f"Windows {platform.release()} (build {wv.build}, {platform.machine()})",
            details={"major": wv.major, "minor": wv.minor, "build": wv.build},
        )
    else:
        _add("os_windows", "fail", f"Plataforma nao suportada: {sys.platform}", remediation="WinGuiAgent requer Windows 10/11.")

    # 2. Python version
    py_ok = sys.version_info >= (3, 11)
    _add(
        "python_runtime",
        "pass" if py_ok else "fail",
        f"Python {platform.python_version()} ({platform.architecture()[0]})",
        details={"executable": sys.executable},
        remediation=None if py_ok else "Atualize para Python 3.11+.",
    )

    # 3. Core dependencies
    core_missing: list[str] = []
    core_vers: dict[str, str | None] = {}
    for mod, dist in (("PIL", "Pillow"), ("numpy", "numpy"), ("uiautomation", "uiautomation")):
        ok, ver = _check_pkg(mod, dist)
        core_vers[dist] = ver
        if not ok:
            core_missing.append(dist)
    _add(
        "core_dependencies",
        "pass" if not core_missing else "fail",
        "Todas as dependencias obrigatorias instaladas" if not core_missing else f"Ausentes: {', '.join(core_missing)}",
        details=core_vers,
        remediation=None if not core_missing else f"Execute: pip install {' '.join(core_missing)}",
    )

    # 4. Optional dependencies (extras + ffmpeg)
    opt_vers: dict[str, Any] = {}
    for mod, dist in (("mss", "mss"), ("pytest", "pytest"), ("pypdfium2", "pypdfium2")):
        ok, ver = _check_pkg(mod, dist)
        opt_vers[dist] = ver if ok else None
    opt_vers["ffmpeg"] = shutil.which("ffmpeg")
    missing_opt = [k for k, v in opt_vers.items() if not v]
    _add(
        "optional_extras",
        "pass" if not missing_opt else "warn",
        "Todos os extras opcionais disponiveis" if not missing_opt else f"Extras opcionais ausentes: {', '.join(missing_opt)}",
        details=opt_vers,
        remediation=(
            "Opcional: pip install -e .[gpu,dev,pdf] e instale ffmpeg para exportar MP4."
            if missing_opt
            else None
        ),
    )

    # 5. DPI Awareness
    dpi_ok = ensure_dpi_awareness() if is_win else False
    _add(
        "dpi_awareness",
        "pass" if dpi_ok else "warn",
        "DPI Per-Monitor V2 ativo" if dpi_ok else "DPI Awareness nao confirmado",
        remediation=None if dpi_ok else "Verifique compatibilidade DPI no Windows.",
    )

    # 6. UAC Elevation
    elev, _ = is_process_elevated() if is_win else (None, 0)
    _add(
        "uac_elevation",
        "pass",
        f"Processo atual: {'Administrador (elevado)' if elev else 'Usuario padrao (nao elevado)'}",
        details={"elevated": elev},
        remediation=(
            "Para controlar aplicativos que rodam como Administrador (UIPI), execute o terminal/daemon como Administrador."
            if not elev
            else None
        ),
    )

    # 7. WinRT OCR + WGC D3D11
    if is_win and check_winrt:
        winrt = _probe_winrt_capabilities()
        langs = winrt.get("ocr_langs") or []
        _add(
            "winrt_ocr",
            "pass" if langs else "warn",
            f"WinRT OCR ativo ({', '.join(langs)})" if langs else "Nenhum pacote de idioma WinRT OCR detectado",
            details={"languages": langs},
            remediation=None if langs else "Instale um pacote de idioma OCR em Configuracoes do Windows > Hora e Idioma.",
        )
        winmd_ok = (
            pathlib.Path(r"C:\Windows\System32\WinMetadata\Windows.Graphics.winmd").is_file()
            and pathlib.Path(r"C:\Windows\System32\WinMetadata\Windows.Foundation.winmd").is_file()
        )
        wgc_ok = bool(winrt.get("wgc_supported")) and winmd_ok
        _add(
            "wgc_d3d11_capture",
            "pass" if wgc_ok else "warn",
            "Windows Graphics Capture D3D11 (ocluida) disponivel" if wgc_ok else "WGC D3D11 indisponivel (usara fallback PrintWindow/mss)",
            details={"wgc_supported": bool(winrt.get("wgc_supported")), "winmd_present": winmd_ok},
        )

    # 8. Isolated Desktop (CreateDesktopW)
    if is_win:
        try:
            desk = IsolatedDesktop()
            desk.create()
            desk.close()
            _add("isolated_desktop", "pass", "CreateDesktopW disponivel e encerrado limpo")
        except Exception as exc:  # noqa: BLE001
            _add(
                "isolated_desktop",
                "warn",
                f"CreateDesktopW indisponivel nesta sessao ({exc})",
                remediation="Use modo background/auto padrao ou execute em sessao interativa WinSta0.",
            )

    # 8b. Windows Sandbox (.wsb full isolation)
    if is_win:
        from win_gui_agent.sandboxes.windows_sandbox import check_windows_sandbox_available

        wsb = check_windows_sandbox_available()
        _add(
            "windows_sandbox",
            "pass" if wsb["available"] else "warn",
            (
                f"Windows Sandbox disponivel ({wsb['exe_path']})"
                if wsb["available"]
                else "Windows Sandbox desabilitado/indisponivel (opcional para isolamento total)"
            ),
            details=wsb,
            remediation=None if wsb["available"] else f"Opcional (Windows Pro/Enterprise): {wsb['enable_command']}",
        )

    # 9. Daemon Port
    port_free = _check_port_available("127.0.0.1", port)
    _add(
        "daemon_port",
        "pass" if port_free else "warn",
        f"Porta 127.0.0.1:{port} livre" if port_free else f"Porta 127.0.0.1:{port} ja esta em uso (daemon ativo ou outro servico)",
        details={"port": int(port), "available": port_free},
        remediation=None if port_free else f"Use --port <outra_porta> ou verifique `wga health --port {port}`.",
    )

    # 10. MCP CLI & Client Registrations
    mcp_bin = shutil.which("win-gui-agent-mcp")
    mcp_clients = _detect_mcp_registrations()
    registered = [k for k, v in mcp_clients.items() if v == "registered"]
    _add(
        "mcp_integration",
        "pass" if mcp_bin else "warn",
        f"Binario MCP encontrado; registrado em: {', '.join(registered) or 'nenhum detectado'}",
        details={"binary": mcp_bin, "clients": mcp_clients},
        remediation=None if mcp_bin else "Reinstale com: pip install -e . --no-build-isolation --no-deps",
    )

    fail_n = sum(1 for c in checks if c["status"] == "fail")
    warn_n = sum(1 for c in checks if c["status"] == "warn")
    pass_n = sum(1 for c in checks if c["status"] == "pass")
    return {
        "version": __version__,
        "ok": fail_n == 0,
        "pass_count": pass_n,
        "warn_count": warn_n,
        "fail_count": fail_n,
        "checks": checks,
    }


def format_doctor_text(report: dict[str, Any]) -> str:
    """Format doctor report cleanly for terminal output."""
    lines = [
        f"WinGuiAgent Doctor v{report['version']} — OK={report['ok']} "
        f"(pass={report['pass_count']}, warn={report['warn_count']}, fail={report['fail_count']})",
        "-" * 78,
    ]
    tags = {"pass": "[PASS]", "warn": "[WARN]", "fail": "[FAIL]"}
    for c in report["checks"]:
        lines.append(f"{tags.get(c['status'], '[INFO]')} {c['name']:<20} {c['summary']}")
        if c.get("remediation"):
            lines.append(f"       -> {c['remediation']}")
    return "\n".join(lines)
