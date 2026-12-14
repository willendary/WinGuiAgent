# -*- coding: utf-8 -*-
"""Modern GPU capture backends: genuine Direct3D11 + IGraphicsCaptureItemInterop (occluded WGC) + mss fallback."""
from __future__ import annotations

import atexit
import json
import os
import pathlib
import queue
import subprocess
import tempfile
import threading
from typing import Any

from PIL import Image

from win_gui_agent.logging_config import get_logger

_log = get_logger("capture_wgc")

# Persistent PowerShell + C# Direct3D11 / WinRT Windows Graphics Capture helper.
# Captures occluded / GPU-accelerated windows (DirectX, OpenGL, Vulkan, Electron, WebView2)
# directly via IGraphicsCaptureItemInterop::CreateForWindow + Direct3D11CaptureFramePool.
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

$winmdGraphics = 'C:\Windows\System32\WinMetadata\Windows.Graphics.winmd'
$winmdFoundation = 'C:\Windows\System32\WinMetadata\Windows.Foundation.winmd'
$rtDll = Join-Path ([System.Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()) 'System.Runtime.WindowsRuntime.dll'
$hasWgcTrue = $false

$csCode = @"
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using System.Threading;
using Windows.Graphics.Capture;
using Windows.Graphics.DirectX;
using Windows.Graphics.DirectX.Direct3D11;

public static class TrueWgcCapture {
    [ComImport, Guid("3628E81B-3CAC-4C60-B7F4-23CE0E0C3356"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IGraphicsCaptureItemInterop {
        IntPtr CreateForWindow([In] IntPtr window, [In] ref Guid iid);
        IntPtr CreateForMonitor([In] IntPtr monitor, [In] ref Guid iid);
    }

    [ComImport, Guid("A9B3D012-3DF2-4EE3-B8D1-8695F457D3C1"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IDirect3DDxgiInterfaceAccess {
        IntPtr GetInterface([In] ref Guid iid);
    }

    [StructLayout(LayoutKind.Sequential)]
    struct D3D11_TEXTURE2D_DESC {
        public uint Width, Height, MipLevels, ArraySize, Format;
        public uint SampleCount, SampleQuality;
        public uint Usage, BindFlags, CPUAccessFlags, MiscFlags;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct D3D11_MAPPED_SUBRESOURCE {
        public IntPtr pData;
        public uint RowPitch;
        public uint DepthPitch;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct RECT { public int Left, Top, Right, Bottom; }

    [DllImport("d3d11.dll")]
    static extern int D3D11CreateDevice(
        IntPtr pAdapter, int DriverType, IntPtr Software, uint Flags,
        IntPtr pFeatureLevels, uint FeatureLevels, uint SDKVersion,
        out IntPtr ppDevice, out int pFeatureLevel, out IntPtr ppImmediateContext);

    [DllImport("d3d11.dll")]
    static extern int CreateDirect3D11DeviceFromDXGIDevice(IntPtr dxgiDevice, out IntPtr graphicsDevice);

    [DllImport("combase.dll", CharSet = CharSet.Unicode)]
    static extern int WindowsCreateString(string sourceString, int length, out IntPtr hstring);

    [DllImport("combase.dll")]
    static extern int WindowsDeleteString(IntPtr hstring);

    [DllImport("combase.dll")]
    static extern int RoGetActivationFactory(IntPtr activatableClassId, [In] ref Guid iid, out IntPtr factory);

    [DllImport("user32.dll")]
    static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("dwmapi.dll")]
    static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out RECT pvAttribute, int cbAttribute);

    // COM vtable delegates for ID3D11Device, ID3D11DeviceContext, ID3D11Texture2D
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate int CreateTexture2DDel(IntPtr device, ref D3D11_TEXTURE2D_DESC desc, IntPtr initialData, out IntPtr texture);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate void GetDescDel(IntPtr texture, out D3D11_TEXTURE2D_DESC desc);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate void CopyResourceDel(IntPtr ctx, IntPtr dst, IntPtr src);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate int MapDel(IntPtr ctx, IntPtr res, uint subresource, uint mapType, uint mapFlags, out D3D11_MAPPED_SUBRESOURCE mapped);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate void UnmapDel(IntPtr ctx, IntPtr res, uint subresource);

    static readonly Guid IID_IGraphicsCaptureItemInterop = new Guid("3628E81B-3CAC-4C60-B7F4-23CE0E0C3356");
    static readonly Guid IID_IGraphicsCaptureItem = new Guid("79C3F95B-31F7-4EC2-A464-632EF5D30760");
    static readonly Guid IID_IDXGIDevice = new Guid("54EC77FA-1377-44E6-8C32-88FD5F44C84C");
    static readonly Guid IID_ID3D11Texture2D = new Guid("6F15AAF2-D208-4E89-9AB4-489535D34F9C");

    static IntPtr _d3dDevice = IntPtr.Zero;
    static IntPtr _d3dContext = IntPtr.Zero;
    static IDirect3DDevice _winrtDevice = null;

    static void EnsureDevice() {
        if (_winrtDevice != null) return;
        int fl;
        // D3D_DRIVER_TYPE_HARDWARE = 1, D3D11_CREATE_DEVICE_BGRA_SUPPORT = 0x20, SDK_VERSION = 7
        int hr = D3D11CreateDevice(IntPtr.Zero, 1, IntPtr.Zero, 0x20, IntPtr.Zero, 0, 7, out _d3dDevice, out fl, out _d3dContext);
        if (hr != 0) {
            // Fallback D3D_DRIVER_TYPE_WARP = 5
            hr = D3D11CreateDevice(IntPtr.Zero, 5, IntPtr.Zero, 0x20, IntPtr.Zero, 0, 7, out _d3dDevice, out fl, out _d3dContext);
            if (hr != 0) throw new Exception("D3D11CreateDevice failed hr=" + hr);
        }
        IntPtr dxgiPtr;
        Guid gDxgi = IID_IDXGIDevice;
        hr = Marshal.QueryInterface(_d3dDevice, ref gDxgi, out dxgiPtr);
        if (hr != 0) throw new Exception("QueryInterface(IDXGIDevice) failed hr=" + hr);
        try {
            IntPtr inspectable;
            hr = CreateDirect3D11DeviceFromDXGIDevice(dxgiPtr, out inspectable);
            if (hr != 0) throw new Exception("CreateDirect3D11DeviceFromDXGIDevice failed hr=" + hr);
            try {
                _winrtDevice = (IDirect3DDevice)Marshal.GetObjectForIUnknown(inspectable);
            } finally {
                Marshal.Release(inspectable);
            }
        } finally {
            Marshal.Release(dxgiPtr);
        }
    }

    static GraphicsCaptureItem CreateItemForWindow(IntPtr hwnd) {
        IntPtr hstr;
        string clsName = "Windows.Graphics.Capture.GraphicsCaptureItem";
        int hr = WindowsCreateString(clsName, clsName.Length, out hstr);
        if (hr != 0) throw new Exception("WindowsCreateString failed hr=" + hr);
        try {
            IntPtr facPtr;
            Guid gInterop = IID_IGraphicsCaptureItemInterop;
            hr = RoGetActivationFactory(hstr, ref gInterop, out facPtr);
            if (hr != 0) throw new Exception("RoGetActivationFactory failed hr=" + hr);
            try {
                var interop = (IGraphicsCaptureItemInterop)Marshal.GetObjectForIUnknown(facPtr);
                Guid gItem = IID_IGraphicsCaptureItem;
                IntPtr itemPtr = interop.CreateForWindow(hwnd, ref gItem);
                if (itemPtr == IntPtr.Zero) throw new Exception("CreateForWindow returned null");
                try {
                    return (GraphicsCaptureItem)Marshal.GetObjectForIUnknown(itemPtr);
                } finally {
                    Marshal.Release(itemPtr);
                }
            } finally {
                Marshal.Release(facPtr);
            }
        } finally {
            WindowsDeleteString(hstr);
        }
    }

    static T GetVTableDelegate<T>(IntPtr comPtr, int slot) {
        IntPtr vtbl = Marshal.ReadIntPtr(comPtr);
        IntPtr fnPtr = Marshal.ReadIntPtr(vtbl, slot * IntPtr.Size);
        return (T)(object)Marshal.GetDelegateForFunctionPointer(fnPtr, typeof(T));
    }

    public static bool CaptureWindowWgc(IntPtr hwnd, string outPath, int timeoutMs) {
        EnsureDevice();
        var item = CreateItemForWindow(hwnd);
        if (item == null || item.Size.Width <= 0 || item.Size.Height <= 0) return false;

        using (var pool = Direct3D11CaptureFramePool.CreateFreeThreaded(
            _winrtDevice, DirectXPixelFormat.B8G8R8A8UIntNormalized, 1, item.Size))
        using (var session = pool.CreateCaptureSession(item))
        using (var evt = new ManualResetEventSlim(false)) {
            try { session.IsCursorCaptureEnabled = false; } catch {}
            try {
                var prop = session.GetType().GetProperty("IsBorderRequired");
                if (prop != null && prop.CanWrite) prop.SetValue(session, false, null);
            } catch {}
            Direct3D11CaptureFrame captured = null;
            pool.FrameArrived += (s, a) => {
                if (captured == null) {
                    captured = s.TryGetNextFrame();
                    if (captured != null) evt.Set();
                }
            };
            session.StartCapture();
            if (!evt.Wait(timeoutMs) || captured == null) return false;

            using (captured) {
                var access = (IDirect3DDxgiInterfaceAccess)captured.Surface;
                Guid gTex = IID_ID3D11Texture2D;
                IntPtr srcTex = access.GetInterface(ref gTex);
                if (srcTex == IntPtr.Zero) return false;
                try {
                    // ID3D11Texture2D::GetDesc is vtable slot 10
                    D3D11_TEXTURE2D_DESC desc;
                    GetVTableDelegate<GetDescDel>(srcTex, 10)(srcTex, out desc);

                    var stagingDesc = desc;
                    stagingDesc.Usage = 3;          // D3D11_USAGE_STAGING
                    stagingDesc.BindFlags = 0;
                    stagingDesc.CPUAccessFlags = 0x20000; // D3D11_CPU_ACCESS_READ
                    stagingDesc.MiscFlags = 0;

                    // ID3D11Device::CreateTexture2D is vtable slot 5
                    IntPtr stagingTex;
                    int hr = GetVTableDelegate<CreateTexture2DDel>(_d3dDevice, 5)(_d3dDevice, ref stagingDesc, IntPtr.Zero, out stagingTex);
                    if (hr != 0) return false;
                    try {
                        // ID3D11DeviceContext::CopyResource = slot 47, Map = slot 14, Unmap = slot 15
                        GetVTableDelegate<CopyResourceDel>(_d3dContext, 47)(_d3dContext, stagingTex, srcTex);
                        D3D11_MAPPED_SUBRESOURCE mapped;
                        hr = GetVTableDelegate<MapDel>(_d3dContext, 14)(_d3dContext, stagingTex, 0, 1, 0, out mapped); // D3D11_MAP_READ = 1
                        if (hr != 0) return false;
                        try {
                            int w = (int)desc.Width;
                            int h = (int)desc.Height;
                            using (var bmp = new Bitmap(w, h, PixelFormat.Format32bppArgb)) {
                                var bd = bmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.WriteOnly, PixelFormat.Format32bppArgb);
                                try {
                                    byte[] row = new byte[w * 4];
                                    for (int y = 0; y < h; y++) {
                                        Marshal.Copy(IntPtr.Add(mapped.pData, y * (int)mapped.RowPitch), row, 0, w * 4);
                                        Marshal.Copy(row, 0, IntPtr.Add(bd.Scan0, y * bd.Stride), w * 4);
                                    }
                                } finally {
                                    bmp.UnlockBits(bd);
                                }
                                bmp.Save(outPath, ImageFormat.Png);
                            }
                            return true;
                        } finally {
                            GetVTableDelegate<UnmapDel>(_d3dContext, 15)(_d3dContext, stagingTex, 0);
                        }
                    } finally {
                        Marshal.Release(stagingTex);
                    }
                } finally {
                    Marshal.Release(srcTex);
                }
            }
        }
    }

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

$compileError = ""
try {
    if ($supported -and (Test-Path $winmdGraphics) -and (Test-Path $winmdFoundation)) {
        $fwDir = [System.Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
        $cp = New-Object System.CodeDom.Compiler.CompilerParameters
        $cp.GenerateInMemory = $true
        $cp.ReferencedAssemblies.Add('System.dll') | Out-Null
        $cp.ReferencedAssemblies.Add('System.Drawing.dll') | Out-Null
        foreach ($dllName in @('System.Runtime.dll', 'System.Runtime.WindowsRuntime.dll', 'System.Runtime.InteropServices.WindowsRuntime.dll')) {
            $dllPath = Join-Path $fwDir $dllName
            if (Test-Path $dllPath) { $cp.ReferencedAssemblies.Add($dllPath) | Out-Null }
        }
        $cp.CompilerOptions = ('/r:"{0}" /r:"{1}"' -f $winmdGraphics, $winmdFoundation)
        $provider = New-Object Microsoft.CSharp.CSharpCodeProvider
        $res = $provider.CompileAssemblyFromSource($cp, $csCode)
        if ($res.Errors.HasErrors) {
            $compileError = ($res.Errors | ForEach-Object { $_.ToString() }) -join '; '
            $hasWgcTrue = $false
        } else {
            $hasWgcTrue = $true
        }
    }
} catch {
    $compileError = $_.Exception.Message
    $hasWgcTrue = $false
}

[Console]::Out.WriteLine((@{ready=$true; wgc_supported=$supported; true_wgc=$hasWgcTrue; compile_error=$compileError} | ConvertTo-Json -Compress))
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
        $ok = $false
        $strat = 'none'
        $wgcErr = ''
        if ($hasWgcTrue) {
            try {
                $ok = [TrueWgcCapture]::CaptureWindowWgc($hwnd, $outPath, 1500)
                if ($ok) { $strat = 'wgc_d3d11' }
            } catch {
                $wgcErr = $_.Exception.Message
                $ok = $false
            }
            if (-not $ok) {
                $ok = [TrueWgcCapture]::CaptureScreenRegion($hwnd, $outPath)
                if ($ok) { $strat = 'dwm_screen' }
            }
        }
        [Console]::Out.WriteLine((@{ok=$ok; strategy=$strat; true_wgc=$hasWgcTrue; wgc_error=$wgcErr} | ConvertTo-Json -Compress))
        [Console]::Out.Flush()
    } catch {
        [Console]::Out.WriteLine((@{ok=$false; error=$_.Exception.Message} | ConvertTo-Json -Compress))
        [Console]::Out.Flush()
    }
}
"""


def _readline_with_timeout(stream: Any, timeout_s: float) -> str:
    q: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)

    def _reader() -> None:
        try:
            q.put((True, stream.readline()))
        except BaseException as exc:  # noqa: BLE001
            q.put((False, exc))

    t = threading.Thread(target=_reader, daemon=True, name="WgaWgcPipeRead")
    t.start()
    try:
        ok, val = q.get(timeout=max(0.1, float(timeout_s)))
    except queue.Empty as exc:
        raise TimeoutError(f"WGC GPU worker timed out after {timeout_s:.1f}s.") from exc
    if not ok:
        raise val
    return str(val)


class _GpuCaptureWorker:
    """Lazy persistent capture worker supporting genuine occluded D3D11 WGC + DWM fallback."""

    def __init__(self, read_timeout_s: float = 8.0) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._script_path: pathlib.Path | None = None
        self.wgc_supported: bool | None = None
        self.true_wgc_available: bool = False
        self.read_timeout_s = float(read_timeout_s)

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
        ready = _readline_with_timeout(self._proc.stdout, timeout_s=max(12.0, self.read_timeout_s))
        if not ready or '"ready"' not in ready:
            self.close()
            raise RuntimeError(f"GPU capture worker failed to start: {ready!r}")
        info = json.loads(ready)
        self.wgc_supported = bool(info.get("wgc_supported", False))
        self.true_wgc_available = bool(info.get("true_wgc", False))
        return self._proc

    def capture_hwnd(self, hwnd: int) -> tuple[str, Image.Image | None]:
        fd, p = tempfile.mkstemp(prefix="wga_wgc_", suffix=".png")
        os.close(fd)
        out_p = pathlib.Path(p)
        try:
            with self._lock:
                proc = self._ensure_started()
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(json.dumps({"hwnd": int(hwnd), "out_path": str(out_p)}) + "\n")
                proc.stdin.flush()
                raw = _readline_with_timeout(proc.stdout, timeout_s=self.read_timeout_s)
                if not raw:
                    self.close()
                    return "none", None
                res = json.loads(raw)
                if not res.get("ok") or not out_p.is_file():
                    return "none", None
                strat = str(res.get("strategy", "wgc_d3d11"))
            with Image.open(out_p) as im:
                return strat, im.convert("RGB")
        except TimeoutError as exc:
            _log.warning("wgc_worker_timeout", extra={"data": {"hwnd": hwnd, "error": str(exc)}})
            with self._lock:
                self.close()
            return "none", None
        except Exception as exc:  # noqa: BLE001
            _log.debug("wgc_capture_fallback", extra={"data": {"hwnd": hwnd, "error": str(exc)}})
            return "none", None
        finally:
            out_p.unlink(missing_ok=True)

    def close(self) -> None:
        if self._proc is not None:
            for stream in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:  # noqa: BLE001
                        pass
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                try:
                    self._proc.kill()
                    self._proc.wait(timeout=1)
                except Exception:  # noqa: BLE001
                    pass
            self._proc = None
        if self._script_path is not None:
            self._script_path.unlink(missing_ok=True)
            self._script_path = None


_GPU_WORKER = _GpuCaptureWorker()
atexit.register(_GPU_WORKER.close)


def capture_window_mss(rect: tuple[int, int, int, int]) -> Image.Image | None:
    """Fast GPU/desktop region capture via mss."""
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
    """Try true occluded D3D11 WGC capture first, then fast mss GPU region fallback."""
    strat, img = _GPU_WORKER.capture_hwnd(hwnd)
    if img is not None:
        return strat, img
    img2 = capture_window_mss(visual_rect)
    if img2 is not None:
        return "mss_gpu", img2
    return "none", None


def shutdown_gpu_worker() -> None:
    _GPU_WORKER.close()
