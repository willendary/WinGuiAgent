# -*- coding: utf-8 -*-
"""Windows Sandbox (.wsb) full-isolation provider with authenticated remote WinGuiAgent daemon."""
from __future__ import annotations

import json
import pathlib
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any
import urllib.parse
import urllib.request
import uuid
from xml.sax.saxutils import escape as xml_escape

from win_gui_agent.config import WindowsSandboxConfig
from win_gui_agent.errors import WinGuiError
from win_gui_agent.sandboxes.base import SandboxProvider

WINDOWS_SANDBOX_EXE = pathlib.Path(r"C:\Windows\System32\WindowsSandbox.exe")
SANDBOX_DESKTOP_ROOT = r"C:\Users\WDAGUtilityAccount\Desktop"
ENABLE_WSB_CMD = "Enable-WindowsOptionalFeature -FeatureName Containers-DisposableClientVM -All -Online"


def check_windows_sandbox_available() -> dict[str, Any]:
    """Check whether Windows Sandbox (WindowsSandbox.exe) is installed and ready on this host."""
    found = shutil.which("WindowsSandbox.exe")
    if found:
        exe = pathlib.Path(found)
    elif WINDOWS_SANDBOX_EXE.is_file():
        exe = WINDOWS_SANDBOX_EXE
    else:
        exe = None

    if exe is not None:
        return {
            "available": True,
            "exe_path": str(exe),
            "enable_command": ENABLE_WSB_CMD,
            "notes": "Windows Sandbox pronto para isolamento completo de mouse, teclado, tela e registro.",
        }
    return {
        "available": False,
        "exe_path": None,
        "enable_command": ENABLE_WSB_CMD,
        "notes": (
            "WindowsSandbox.exe nao encontrado (recurso opcional desabilitado ou edicao Home). "
            "Ative em Windows 10/11 Pro/Enterprise como Administrador com: " + ENABLE_WSB_CMD
        ),
    }


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def generate_wsb_xml(
    *,
    mapped_folders: list[dict[str, Any]],
    logon_command: str,
    vgpu: str = "Default",
    networking: str = "Enable",
    memory_mb: int = 4096,
    clipboard_redirection: str = "Disable",
    audio_input: str = "Disable",
    printer_redirection: str = "Disable",
) -> str:
    """Generate a valid, XML-escaped Windows Sandbox (.wsb) configuration document."""
    lines = [
        "<Configuration>",
        f"  <VGpu>{xml_escape(vgpu)}</VGpu>",
        f"  <Networking>{xml_escape(networking)}</Networking>",
        f"  <MemoryInMB>{max(1024, int(memory_mb))}</MemoryInMB>",
        f"  <ClipboardRedirection>{xml_escape(clipboard_redirection)}</ClipboardRedirection>",
        f"  <AudioInput>{xml_escape(audio_input)}</AudioInput>",
        f"  <PrinterRedirection>{xml_escape(printer_redirection)}</PrinterRedirection>",
        "  <MappedFolders>",
    ]
    for mf in mapped_folders:
        host_f = str(mf["host_folder"])
        sb_f = str(mf["sandbox_folder"])
        ro = "true" if bool(mf.get("read_only", True)) else "false"
        lines.extend(
            [
                "    <MappedFolder>",
                f"      <HostFolder>{xml_escape(host_f)}</HostFolder>",
                f"      <SandboxFolder>{xml_escape(sb_f)}</SandboxFolder>",
                f"      <ReadOnly>{ro}</ReadOnly>",
                "    </MappedFolder>",
            ]
        )
    lines.extend(
        [
            "  </MappedFolders>",
            "  <LogonCommand>",
            f"    <Command>{xml_escape(logon_command)}</Command>",
            "  </LogonCommand>",
            "</Configuration>",
            "",
        ]
    )
    return "\n".join(lines)


def generate_bootstrap_ps1(
    *,
    sandbox_exchange_dir: str,
    sandbox_python_dir: str,
    sandbox_pkg_dir: str,
    port: int,
    auth_token: str,
    sandbox_site_packages: str = "",
) -> str:
    """Generate PowerShell logon bootstrap script that starts authenticated WinGuiAgent inside Windows Sandbox."""
    py_dir = sandbox_python_dir.rstrip("\\")
    ex_dir = sandbox_exchange_dir.rstrip("\\")
    py_exe = f"{py_dir}\\python.exe"
    py_path_entries = [sandbox_pkg_dir]
    if sandbox_site_packages:
        py_path_entries.append(sandbox_site_packages)
    py_path_str = ";".join(py_path_entries)
    out_dir = f"{ex_dir}\\out"
    ready_file = f"{ex_dir}\\ready.json"
    ready_tmp = f"{ex_dir}\\ready.tmp"
    log_file = f"{ex_dir}\\daemon.log"

    return "\n".join(
        [
            "$ErrorActionPreference = 'Continue'",
            f"$ExchangeDir = {_ps_quote(sandbox_exchange_dir)}",
            f"$OutDir = {_ps_quote(out_dir)}",
            f"$ReadyFile = {_ps_quote(ready_file)}",
            f"$ReadyTmp = {_ps_quote(ready_tmp)}",
            f"$LogFile = {_ps_quote(log_file)}",
            f"$PyExe = {_ps_quote(py_exe)}",
            f"$Port = {int(port)}",
            f"$Token = {_ps_quote(auth_token)}",
            f"$env:PYTHONPATH = {_ps_quote(py_path_str)}",
            "$env:WINGUI_AUTH_TOKEN = $Token",
            "$env:WINGUI_NO_STEAL = '0'",
            "New-Item -ItemType Directory -Force -Path $OutDir | Out-Null",
            "",
            "function Get-SandboxIPv4 {",
            "  $ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |",
            "    Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' }",
            "  if ($ips) { return ($ips | Select-Object -First 1).IPAddress }",
            "  return '127.0.0.1'",
            "}",
            "",
            "$HostIp = Get-SandboxIPv4",
            "function Write-ReadyState([string]$status, [string]$errMsg = '') {",
            "  $obj = @{",
            "    status = $status",
            "    host = $HostIp",
            "    port = $Port",
            "    remote_url = \"http://${HostIp}:${Port}\"",
            "    viewer_url = \"http://${HostIp}:${Port}/viewer?stream=1&token=$Token\"",
            "    error = $errMsg",
            "  }",
            "  ($obj | ConvertTo-Json -Compress) | Set-Content -Path $ReadyTmp -Encoding UTF8",
            "  Move-Item -Force -Path $ReadyTmp -Destination $ReadyFile",
            "}",
            "",
            "if (-not (Test-Path $PyExe)) {",
            "  Write-ReadyState 'error' \"Python nao encontrado em $PyExe\"",
            "  exit 1",
            "}",
            "",
            "# Allow host access through Windows Sandbox firewall for the daemon port",
            "New-NetFirewallRule -DisplayName 'WinGuiAgent Sandbox' -Direction Inbound -Protocol TCP -LocalPort $Port -Action Allow -ErrorAction SilentlyContinue | Out-Null",
            "Write-ReadyState 'starting' ''",
            "",
            "$proc = Start-Process -FilePath $PyExe -ArgumentList @('-m','win_gui_agent','serve','--host','0.0.0.0','--port',\"$Port\",'--auth-token',$Token,'--out-dir',$OutDir) -PassThru -WindowStyle Hidden -RedirectStandardOutput $LogFile -RedirectStandardError ($LogFile + '.err')",
            "$deadline = (Get-Date).AddSeconds(30)",
            "$healthy = $false",
            "while ((Get-Date) -lt $deadline) {",
            "  try {",
            "    $resp = Invoke-RestMethod -Uri \"http://127.0.0.1:${Port}/health\" -Headers @{ Authorization = \"Bearer $Token\" } -TimeoutSec 2",
            "    if ($resp.ok) { $healthy = $true; break }",
            "  } catch {}",
            "  Start-Sleep -Milliseconds 500",
            "}",
            "if ($healthy) {",
            "  Write-ReadyState 'ready' ''",
            "} else {",
            "  Write-ReadyState 'error' 'WinGuiAgent daemon nao respondeu em /health dentro de 30s'",
            "}",
            "",
        ]
    )


def _discover_package_root() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2]


def _discover_site_packages(python_dir: pathlib.Path) -> pathlib.Path | None:
    cand = python_dir / "Lib" / "site-packages"
    if cand.is_dir():
        return cand
    for p in sys.path:
        pp = pathlib.Path(p)
        if pp.name.lower() == "site-packages" and pp.is_dir():
            return pp
    return None


class WindowsSandboxProvider(SandboxProvider):
    """Full kernel-level Windows Sandbox (.wsb) isolation with auto-bootstrapped remote WinGuiAgent daemon."""

    kind = "windows_sandbox"

    def __init__(
        self,
        cfg: WindowsSandboxConfig,
        *,
        exe_path: str = "",
        session_id: str | None = None,
    ) -> None:
        self.cfg = cfg
        self.exe_path = exe_path
        self.session_id = session_id or uuid.uuid4().hex[:10]
        root = pathlib.Path(cfg.temp_root) if cfg.temp_root else (pathlib.Path(tempfile.gettempdir()) / "win_gui_agent")
        self.tmp_dir = (root / f"wsb_{self.session_id}").resolve()
        self.exchange_dir = self.tmp_dir / "exchange"
        self.wsb_path = self.tmp_dir / f"win_gui_agent_{self.session_id}.wsb"
        self.bootstrap_path = self.exchange_dir / "bootstrap.ps1"
        self.ready_path = self.exchange_dir / "ready.json"
        self.auth_token = secrets.token_urlsafe(24)
        self.proc: subprocess.Popen | None = None
        self.remote_url: str = ""
        self.viewer_url: str = ""
        self.sandbox_exe_path: str = cfg.sandbox_app_exe or ""
        self.mapped_folders: list[dict[str, Any]] = []

    def _build_layout(self) -> tuple[list[dict[str, Any]], str]:
        pkg_root = _discover_package_root()
        py_host_dir = pathlib.Path(self.cfg.python_host_dir).resolve() if self.cfg.python_host_dir else pathlib.Path(sys.base_prefix).resolve()
        site_pkgs = _discover_site_packages(py_host_dir)

        sb_exchange = f"{SANDBOX_DESKTOP_ROOT}\\wga_exchange"
        sb_pkg = f"{SANDBOX_DESKTOP_ROOT}\\wga_pkg"
        sb_python = f"{SANDBOX_DESKTOP_ROOT}\\wga_python"
        sb_site = f"{SANDBOX_DESKTOP_ROOT}\\wga_site"
        sb_app_dir = f"{SANDBOX_DESKTOP_ROOT}\\wga_app"

        folders: list[dict[str, Any]] = [
            {"host_folder": str(self.exchange_dir), "sandbox_folder": sb_exchange, "read_only": False},
            {"host_folder": str(pkg_root), "sandbox_folder": sb_pkg, "read_only": True},
            {"host_folder": str(py_host_dir), "sandbox_folder": sb_python, "read_only": True},
        ]
        if site_pkgs is not None and site_pkgs != (py_host_dir / "Lib" / "site-packages"):
            folders.append({"host_folder": str(site_pkgs), "sandbox_folder": sb_site, "read_only": True})
            eff_sb_site = sb_site
        else:
            eff_sb_site = f"{sb_python}\\Lib\\site-packages"

        # Auto-map target executable directory into Sandbox when exe_path is a local host file
        if self.exe_path and not self.sandbox_exe_path:
            exe_p = pathlib.Path(self.exe_path)
            if exe_p.is_file():
                folders.append({"host_folder": str(exe_p.resolve().parent), "sandbox_folder": sb_app_dir, "read_only": True})
                self.sandbox_exe_path = f"{sb_app_dir}\\{exe_p.name}"
            else:
                # Built-in Windows executables like notepad.exe/calc.exe exist natively inside Sandbox
                self.sandbox_exe_path = self.exe_path

        for extra in self.cfg.mapped_folders:
            if extra.get("host_folder") and extra.get("sandbox_folder"):
                folders.append(
                    {
                        "host_folder": str(pathlib.Path(str(extra["host_folder"])).resolve()),
                        "sandbox_folder": str(extra["sandbox_folder"]),
                        "read_only": bool(extra.get("read_only", True)),
                    }
                )

        self.mapped_folders = folders
        ps1 = generate_bootstrap_ps1(
            sandbox_exchange_dir=sb_exchange,
            sandbox_python_dir=sb_python,
            sandbox_pkg_dir=sb_pkg,
            port=self.cfg.port,
            auth_token=self.auth_token,
            sandbox_site_packages=eff_sb_site,
        )
        return folders, ps1

    def generate_files(self) -> dict[str, Any]:
        """Materialize exchange folder, bootstrap.ps1, and session .wsb on disk without launching."""
        assert self.tmp_dir is not None
        self.exchange_dir.mkdir(parents=True, exist_ok=True)
        folders, ps1 = self._build_layout()
        self.bootstrap_path.write_text(ps1, encoding="utf-8")

        sb_ps1 = f"{SANDBOX_DESKTOP_ROOT}\\wga_exchange\\bootstrap.ps1"
        logon_cmd = f"powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File {sb_ps1}"
        wsb_xml = generate_wsb_xml(
            mapped_folders=folders,
            logon_command=logon_cmd,
            vgpu=self.cfg.vgpu,
            networking=self.cfg.networking,
            memory_mb=self.cfg.memory_mb,
            clipboard_redirection=self.cfg.clipboard_redirection,
            audio_input=self.cfg.audio_input,
            printer_redirection=self.cfg.printer_redirection,
        )
        self.wsb_path.write_text(wsb_xml, encoding="utf-8")
        return {
            "kind": self.kind,
            "session_id": self.session_id,
            "wsb_path": str(self.wsb_path),
            "bootstrap_path": str(self.bootstrap_path),
            "exchange_dir": str(self.exchange_dir),
            "sandbox_exe_path": self.sandbox_exe_path,
            "mapped_folders": folders,
        }

    def wait_until_ready(self, timeout_s: float | None = None) -> dict[str, Any]:
        """Poll exchange/ready.json until the in-sandbox WinGuiAgent daemon reports ready."""
        deadline = time.monotonic() + float(timeout_s if timeout_s is not None else self.cfg.wait_ready_s)
        last_state: dict[str, Any] = {}
        while time.monotonic() < deadline:
            if self.ready_path.is_file():
                try:
                    raw = self.ready_path.read_text(encoding="utf-8-sig").strip()
                    if raw:
                        data = json.loads(raw)
                        last_state = data
                        st = str(data.get("status", "")).lower()
                        if st == "ready":
                            self.remote_url = str(data.get("remote_url") or f"http://{data['host']}:{data['port']}").rstrip("/")
                            self.viewer_url = str(data.get("viewer_url") or f"{self.remote_url}/viewer?stream=1&token={self.auth_token}")
                            return data
                        if st == "error":
                            raise WinGuiError(
                                f"Falha no bootstrap dentro do Windows Sandbox: {data.get('error') or 'erro desconhecido'}",
                                details=data,
                            )
                except json.JSONDecodeError:
                    pass
            time.sleep(0.5)
        raise TimeoutError(
            f"Windows Sandbox nao ficou pronto dentro de {timeout_s or self.cfg.wait_ready_s}s "
            f"(ultimo estado: {last_state or 'nenhum ready.json gerado'})."
        )

    def prepare(self, *, launch: bool = True, wait_ready: bool = True) -> dict[str, Any]:
        info = self.generate_files()
        if not launch:
            return {**info, "launched": False, "ready": False}

        avail = check_windows_sandbox_available()
        if not avail["available"] or not avail["exe_path"]:
            raise WinGuiError(
                "Windows Sandbox nao esta disponivel nesta maquina.",
                hint=f"Ative como Administrador com: {ENABLE_WSB_CMD}",
                details={"wsb_path": str(self.wsb_path), **avail},
            )

        self.proc = subprocess.Popen([str(avail["exe_path"]), str(self.wsb_path)])
        ready_data: dict[str, Any] = {}
        if wait_ready:
            ready_data = self.wait_until_ready()
        return {
            **info,
            "launched": True,
            "ready": bool(ready_data),
            "sandbox_pid": int(self.proc.pid),
            "remote_url": self.remote_url,
            "viewer_url": self.viewer_url,
        }

    def cleanup(self) -> dict[str, Any]:
        remote_stopped = False
        if self.remote_url:
            try:
                parsed = urllib.parse.urlparse(self.remote_url)
                if parsed.scheme in ("http", "https"):
                    req = urllib.request.Request(
                        f"{self.remote_url}/stop",
                        data=json.dumps({"shutdown_daemon": True}).encode("utf-8"),
                        headers={
                            "Content-Type": "application/json",
                            "Authorization": f"Bearer {self.auth_token}",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=4) as resp:  # nosec B310 - scheme validated above
                        resp.read()
                    remote_stopped = True
            except Exception:  # noqa: BLE001
                pass

        proc_terminated = False
        if self.proc is not None:
            try:
                if self.proc.poll() is None:
                    self.proc.terminate()
                    self.proc.wait(timeout=5)
                proc_terminated = True
            except Exception:  # noqa: BLE001
                try:
                    self.proc.kill()
                    proc_terminated = True
                except Exception:  # noqa: BLE001
                    pass
            self.proc = None

        if self.tmp_dir and self.tmp_dir.exists():
            shutil.rmtree(self.tmp_dir, ignore_errors=True)

        return {
            "kind": self.kind,
            "remote_stopped": remote_stopped,
            "sandbox_terminated": proc_terminated,
            "tmp_dir_exists": bool(self.tmp_dir and self.tmp_dir.exists()),
            "reg_key_exists": False,
        }
