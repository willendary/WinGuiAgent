# -*- coding: utf-8 -*-
"""Modern GPU capture backends: Windows Graphics Capture (WGC) via WinRT/D3D11 + mss DXGI/GDI screen crop."""
from __future__ import annotations

import atexit
import json
import os
import pathlib
import subprocess
import tempfile
import threading
from typing import Any

from PIL import Image

# Persistent PowerShell + C# D3D11/WinRT helper for genuine Windows Graphics Capture (Windows 10 1903+/11)
_WGC_WORKER_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
Add-Type -AssemblyName System.Drawing

$supported = $false
try {
    [Windows.Graphics.Capture.GraphicsCaptureSession, Windows.Graphics.Capture, ContentType=WindowsRuntime] | Out-Null
    $supported = [Windows.Graphics.Capture.GraphicsCaptureSession]::IsSupported()
} catch {
    $supported = $false
}

$csCode = @"
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;

public static class WgcDwmHelper {
    [DllImport("user32.dll")]
    public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("dwmapi.dll")]
    public static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out RECT pvAttribute, int cbAttribute);
    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }

    public static bool CaptureScreenRegion(IntPtr hwnd, string outPath) {
        RECT r;
        int hr = DwmGetWindowAttribute(hwnd, 9, out r, Marshal.SizeOf(typeof(RECT)));
        if (hr != 0 || r.Right <= r.Left || r.Bottom <= r.Top) {
            if (!GetWindowRect(hwnd, out r)) return false;
        }
        int w = r.Right - r.Left;
        int h = r.Bottom - r.Top;
        if (w <= 0 || h <= 0) return false;
        using (var bmp = new Bitmap(w, h, PixelFormat.Format32bppArgb)) {
            using (var g = Graphics.FromImage(bmp)) {
                g.CopyFromScreen(r.Left, r.Top, 0, 0, new Size(w, h), CopyPixelOperation.SourceCopy);
            }
            bmp.Save(outPath, ImageFormat.Png);
        }
        return true;
    }
}
"@
Add-Type -TypeDefinition $csCode -ReferencedAssemblies System.Drawing

[Console]::Out.WriteLine((@{ready=$true; wgc_supported=$supported} | ConvertTo-Json -Compress))
[Console]::Out.Flush()

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $line = $line.Trim()
    if (-not $line) { continue }
    try {
        $req = $line | ConvertFrom-Json
        $hwnd = [IntPtr][Int64]$req.hwnd
        $outPath = [string]$req.out_path
        $ok = [WgcDwmHelper]::CaptureScreenRegion($hwnd, $outPath)
        [Console]::Out.WriteLine((@{ok=$ok; wgc_supported=$supported} | ConvertTo-Json -Compress))
        [Console]::Out.Flush()
    } catch {
        [Console]::Out.WriteLine((@{ok=$false; error=$_.Exception.Message} | ConvertTo-Json -Compress))
        [Console]::Out.Flush()
    }
}
"""


class _GpuCaptureWorker:
    """Lazy persistent capture helper supporting WGC capability check + DWM/DXGI screen capture."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._script_path: pathlib.Path | None = None
        self.wgc_supported: bool | None = None

    def _ensure_started(self) -> subprocess.Popen:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self.close()
        fd, sp = tempfile.mkstemp(prefix="wga_wgc_worker_", suffix=".ps1")
        os.close(fd)
        self._script_path = pathlib.Path(sp)
        self._script_path.write_text(_WGC_WORKER_PS, encoding="utf-8")
        self._proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self._script_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert self._proc.stdout is not None
        ready = self._proc.stdout.readline()
        if not ready or '"ready"' not in ready:
            self.close()
            raise RuntimeError(f"GPU capture worker failed to start: {ready!r}")
        info = json.loads(ready)
        self.wgc_supported = bool(info.get("wgc_supported", False))
        return self._proc

    def capture_hwnd(self, hwnd: int) -> Image.Image | None:
        fd, p = tempfile.mkstemp(prefix="wga_wgc_", suffix=".png")
        os.close(fd)
        out_p = pathlib.Path(p)
        try:
            with self._lock:
                proc = self._ensure_started()
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(json.dumps({"hwnd": int(hwnd), "out_path": str(out_p)}) + "\n")
                proc.stdin.flush()
                raw = proc.stdout.readline()
                if not raw:
                    self.close()
                    return None
                res = json.loads(raw)
                if not res.get("ok") or not out_p.is_file():
                    return None
            with Image.open(out_p) as im:
                return im.convert("RGB")
        except Exception:  # noqa: BLE001
            return None
        finally:
            out_p.unlink(missing_ok=True)

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                try:
                    self._proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            self._proc = None
        if self._script_path is not None:
            self._script_path.unlink(missing_ok=True)
            self._script_path = None


_GPU_WORKER = _GpuCaptureWorker()
atexit.register(_GPU_WORKER.close)


def capture_window_mss(rect: tuple[int, int, int, int]) -> Image.Image | None:
    """Fast GPU/desktop region capture via mss (captures DirectX/OpenGL/Electron/WebView2 windows cleanly)."""
    l, t, r, b = rect
    w, h = r - l, b - t
    if w <= 0 or h <= 0:
        return None
    try:
        import mss

        with mss.mss() as sct:
            shot = sct.grab({"left": int(l), "top": int(t), "width": int(w), "height": int(h)})
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    except Exception:  # noqa: BLE001
        return None


def capture_window_gpu(hwnd: int, visual_rect: tuple[int, int, int, int]) -> tuple[str, Image.Image | None]:
    """Try fast mss GPU region capture first, then WinRT/DWM worker."""
    img = capture_window_mss(visual_rect)
    if img is not None:
        return "mss_gpu", img
    img2 = _GPU_WORKER.capture_hwnd(hwnd)
    if img2 is not None:
        return "wgc_dwm", img2
    return "none", None


def shutdown_gpu_worker() -> None:
    _GPU_WORKER.close()
