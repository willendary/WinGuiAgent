# -*- coding: utf-8 -*-
"""DPI-aware Win32 + Process Tree + Multi-strategy Capture + Input Backend for any Windows app."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import io
import pathlib
import subprocess
import time
from typing import Any, Iterable

from PIL import Image, ImageDraw
import uiautomation as auto

u32 = ctypes.windll.user32
g32 = ctypes.windll.gdi32
k32 = ctypes.windll.kernel32
try:
    dwm = ctypes.windll.dwmapi
except Exception:  # noqa: BLE001
    dwm = None

# ---------------------------------------------------------------------------
# Explicit 64-bit ctypes signatures (prevents OverflowError on 64-bit HWND/HDC)
# ---------------------------------------------------------------------------
u32.GetDC.argtypes = [wt.HWND]
u32.GetDC.restype = wt.HDC
u32.GetWindowDC.argtypes = [wt.HWND]
u32.GetWindowDC.restype = wt.HDC
u32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
u32.ReleaseDC.restype = ctypes.c_int
u32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
u32.PrintWindow.restype = wt.BOOL
u32.IsWindow.argtypes = [wt.HWND]
u32.IsWindow.restype = wt.BOOL
u32.IsWindowVisible.argtypes = [wt.HWND]
u32.IsWindowVisible.restype = wt.BOOL
u32.IsWindowEnabled.argtypes = [wt.HWND]
u32.IsWindowEnabled.restype = wt.BOOL
u32.IsIconic.argtypes = [wt.HWND]
u32.IsIconic.restype = wt.BOOL
u32.GetForegroundWindow.argtypes = []
u32.GetForegroundWindow.restype = wt.HWND
u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
u32.GetWindowRect.restype = wt.BOOL
u32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
u32.GetClientRect.restype = wt.BOOL
u32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
u32.GetWindowTextW.restype = ctypes.c_int
u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
u32.GetClassNameW.restype = ctypes.c_int
u32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
u32.GetWindowLongW.restype = wt.LONG
u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
u32.GetWindowThreadProcessId.restype = wt.DWORD
u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
u32.PostMessageW.restype = wt.BOOL
u32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
u32.SendMessageW.restype = ctypes.c_ssize_t
u32.SendMessageTimeoutW.argtypes = [
    wt.HWND,
    wt.UINT,
    wt.WPARAM,
    wt.LPARAM,
    wt.UINT,
    wt.UINT,
    ctypes.POINTER(ctypes.c_size_t),
]
u32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
u32.SetFocus.argtypes = [wt.HWND]
u32.SetFocus.restype = wt.HWND
u32.SetForegroundWindow.argtypes = [wt.HWND]
u32.SetForegroundWindow.restype = wt.BOOL
u32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
u32.ShowWindow.restype = wt.BOOL
u32.MoveWindow.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.BOOL]
u32.MoveWindow.restype = wt.BOOL
u32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
u32.AttachThreadInput.restype = wt.BOOL
u32.ScreenToClient.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
u32.ScreenToClient.restype = wt.BOOL
u32.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
u32.ClientToScreen.restype = wt.BOOL
u32.ChildWindowFromPointEx.argtypes = [wt.HWND, wt.POINT, wt.UINT]
u32.ChildWindowFromPointEx.restype = wt.HWND
u32.GetMenu.argtypes = [wt.HWND]
u32.GetMenu.restype = wt.HMENU
u32.GetMenuItemCount.argtypes = [wt.HMENU]
u32.GetMenuItemCount.restype = ctypes.c_int
u32.GetMenuStringW.argtypes = [wt.HMENU, wt.UINT, wt.LPWSTR, ctypes.c_int, wt.UINT]
u32.GetMenuStringW.restype = ctypes.c_int
u32.GetSubMenu.argtypes = [wt.HMENU, ctypes.c_int]
u32.GetSubMenu.restype = wt.HMENU
u32.GetMenuItemID.argtypes = [wt.HMENU, ctypes.c_int]
u32.GetMenuItemID.restype = wt.UINT
u32.GetMenuState.argtypes = [wt.HMENU, wt.UINT, wt.UINT]
u32.GetMenuState.restype = wt.UINT
u32.GetWindow.argtypes = [wt.HWND, wt.UINT]
u32.GetWindow.restype = wt.HWND
u32.EnumWindows.argtypes = [ctypes.c_void_p, wt.LPARAM]
u32.EnumWindows.restype = wt.BOOL
u32.EnumChildWindows.argtypes = [wt.HWND, ctypes.c_void_p, wt.LPARAM]
u32.EnumChildWindows.restype = wt.BOOL
u32.GetSystemMetrics.argtypes = [ctypes.c_int]
u32.GetSystemMetrics.restype = ctypes.c_int
u32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
u32.SetCursorPos.restype = wt.BOOL

g32.CreateCompatibleDC.argtypes = [wt.HDC]
g32.CreateCompatibleDC.restype = wt.HDC
g32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
g32.CreateCompatibleBitmap.restype = wt.HBITMAP
g32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
g32.SelectObject.restype = wt.HGDIOBJ
g32.DeleteObject.argtypes = [wt.HGDIOBJ]
g32.DeleteObject.restype = wt.BOOL
g32.DeleteDC.argtypes = [wt.HDC]
g32.DeleteDC.restype = wt.BOOL
g32.BitBlt.argtypes = [
    wt.HDC,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wt.HDC,
    ctypes.c_int,
    ctypes.c_int,
    wt.DWORD,
]
g32.BitBlt.restype = wt.BOOL
g32.GetDIBits.argtypes = [
    wt.HDC,
    wt.HBITMAP,
    wt.UINT,
    wt.UINT,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wt.UINT,
]
g32.GetDIBits.restype = ctypes.c_int

k32.GetCurrentThreadId.argtypes = []
k32.GetCurrentThreadId.restype = wt.DWORD
k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
k32.CloseHandle.argtypes = [wt.HANDLE]
k32.CloseHandle.restype = wt.BOOL
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.OpenProcess.restype = wt.HANDLE
k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
k32.GetExitCodeProcess.restype = wt.BOOL

if dwm is not None:
    dwm.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
    dwm.DwmGetWindowAttribute.restype = ctypes.c_long

# ---------------------------------------------------------------------------
# Win32 Constants
# ---------------------------------------------------------------------------
WM_SETFOCUS = 0x0007
WM_SETTEXT = 0x000C
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_CLOSE = 0x0010
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_COMMAND = 0x0111
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A
WM_MOUSEHWHEEL = 0x020E
WM_PRINT = 0x0317
WM_CUT = 0x0300
WM_COPY = 0x0301
WM_PASTE = 0x0302
WM_UNDO = 0x0304
MN_GETHMENU = 0x01E1
EM_SETSEL = 0x00B1
EM_GETPASSWORDCHAR = 0x00D2
BM_CLICK = 0x00F5

GWL_STYLE = -16
ES_PASSWORD = 0x0020
GW_OWNER = 4
MF_BYPOSITION = 0x0400
MF_GRAYED = 0x0001
MF_DISABLED = 0x0002
SMTO_ABORTIFHUNG = 0x0002
SRCCOPY = 0x00CC0020
DWMWA_EXTENDED_FRAME_BOUNDS = 9
PRF_CHECKVISIBLE = 0x00000001
PRF_NONCLIENT = 0x00000002
PRF_CLIENT = 0x00000004
PRF_ERASEBKGND = 0x00000008
PRF_CHILDREN = 0x00000010

MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_MBUTTON = 0x0010
CWP_SKIPINVISIBLE = 0x0001
CWP_SKIPDISABLED = 0x0002
WHEEL_DELTA = 120

SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_SHOWMINIMIZED = 2
SW_SHOWMAXIMIZED = 3
SW_RESTORE = 9

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259

# SendInput structs (used ONLY in explicit foreground mode)
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

MODIFIER_VKS: dict[str, int] = {
    "CTRL": 0x11,
    "CONTROL": 0x11,
    "SHIFT": 0x10,
    "ALT": 0x12,
    "WIN": 0x5B,
    "META": 0x5B,
}

VK_MAP: dict[str, int] = {
    "BACK": 0x08,
    "BACKSPACE": 0x08,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "SHIFT": 0x10,
    "CTRL": 0x11,
    "ALT": 0x12,
    "PAUSE": 0x13,
    "CAPSLOCK": 0x14,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "SPACE": 0x20,
    "PGUP": 0x21,
    "PAGEUP": 0x21,
    "PGDN": 0x22,
    "PAGEDOWN": 0x22,
    "END": 0x23,
    "HOME": 0x24,
    "LEFT": 0x25,
    "UP": 0x26,
    "RIGHT": 0x27,
    "DOWN": 0x28,
    "PRINTSCREEN": 0x2C,
    "INSERT": 0x2D,
    "INS": 0x2D,
    "DELETE": 0x2E,
    "DEL": 0x2E,
    "WIN": 0x5B,
    "APPS": 0x5D,
    "NUMPAD0": 0x60,
    "NUMPAD1": 0x61,
    "NUMPAD2": 0x62,
    "NUMPAD3": 0x63,
    "NUMPAD4": 0x64,
    "NUMPAD5": 0x65,
    "NUMPAD6": 0x66,
    "NUMPAD7": 0x67,
    "NUMPAD8": 0x68,
    "NUMPAD9": 0x69,
    "F1": 0x70,
    "F2": 0x71,
    "F3": 0x72,
    "F4": 0x73,
    "F5": 0x74,
    "F6": 0x75,
    "F7": 0x76,
    "F8": 0x77,
    "F9": 0x78,
    "F10": 0x79,
    "F11": 0x7A,
    "F12": 0x7B,
}


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", wt.LONG),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    ]


k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
k32.Process32FirstW.restype = wt.BOOL
k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
k32.Process32NextW.restype = wt.BOOL


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wt.DWORD),
        ("wParamL", wt.WORD),
        ("wParamH", wt.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUT_UNION)]


u32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
u32.SendInput.restype = wt.UINT

_DPI_INITIALIZED = False


def ensure_dpi_awareness() -> bool:
    """Enable Per-Monitor V2 DPI awareness so Win32 rects match physical pixels and UIA bounds."""
    global _DPI_INITIALIZED
    if _DPI_INITIALIZED:
        return True
    _DPI_INITIALIZED = True
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (DPI_AWARENESS_CONTEXT)-4
        u32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        u32.SetProcessDpiAwarenessContext.restype = wt.BOOL
        if u32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        shcore = ctypes.windll.shcore
        if shcore.SetProcessDpiAwareness(2) == 0:
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        return bool(u32.SetProcessDPIAware())
    except Exception:  # noqa: BLE001
        return False


ensure_dpi_awareness()


# ---------------------------------------------------------------------------
# Basic Helpers & Process Tree Discovery
# ---------------------------------------------------------------------------
def _make_lparam(x: int, y: int) -> int:
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def norm_label(s: str) -> str:
    return s.replace("&", "").strip().lower()


def get_window_text(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    u32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def get_class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    u32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def is_password_control(hwnd: int) -> bool:
    """Return True if hwnd appears to be a password-masked edit control."""
    style = int(u32.GetWindowLongW(hwnd, GWL_STYLE))
    if style & ES_PASSWORD:
        return True
    cls_l = get_class_name(hwnd).lower()
    if "edit" in cls_l:
        res = ctypes.c_size_t()
        ok = u32.SendMessageTimeoutW(hwnd, EM_GETPASSWORDCHAR, 0, 0, SMTO_ABORTIFHUNG, 150, ctypes.byref(res))
        if ok and res.value != 0:
            return True
    return False


def get_control_text(hwnd: int, max_chars: int = 512) -> str:
    """Safely read window/control text across processes without leaking password fields."""
    if is_password_control(hwnd):
        return "***"
    txt = get_window_text(hwnd)
    if txt:
        return txt
    # Cross-process WM_GETTEXT fallback for Edit / RichEdit / ComboBox / etc.
    length_res = ctypes.c_size_t()
    ok = u32.SendMessageTimeoutW(hwnd, WM_GETTEXTLENGTH, 0, 0, SMTO_ABORTIFHUNG, 250, ctypes.byref(length_res))
    if not ok or length_res.value <= 0:
        return ""
    n = min(int(length_res.value) + 1, max_chars)
    buf = ctypes.create_unicode_buffer(n)
    got = ctypes.c_size_t()
    ok2 = u32.SendMessageTimeoutW(
        hwnd, WM_GETTEXT, n, ctypes.addressof(buf), SMTO_ABORTIFHUNG, 250, ctypes.byref(got)
    )
    return buf.value if ok2 else ""


def get_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wt.RECT()
    u32.GetWindowRect(hwnd, ctypes.byref(r))
    return (int(r.left), int(r.top), int(r.right), int(r.bottom))


def get_visual_rect(hwnd: int) -> tuple[int, int, int, int]:
    """Return DWM extended frame bounds (without invisible drop shadow) when available."""
    if dwm is not None:
        r = wt.RECT()
        hr = dwm.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r))
        if hr == 0 and r.right > r.left and r.bottom > r.top:
            return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    return get_rect(hwnd)


def center_screen_xy(hwnd: int) -> list[int]:
    l, t, r, b = get_rect(hwnd)
    return [(l + r) // 2, (t + b) // 2]


def _snapshot_processes() -> list[tuple[int, int, str]]:
    """Return list of (pid, parent_pid, exe_name) for all running Windows processes."""
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wt.HANDLE(-1).value or not snap:
        return []
    out: list[tuple[int, int, str]] = []
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if k32.Process32FirstW(snap, ctypes.byref(pe)):
            while True:
                out.append((int(pe.th32ProcessID), int(pe.th32ParentProcessID), str(pe.szExeFile)))
                if not k32.Process32NextW(snap, ctypes.byref(pe)):
                    break
    finally:
        k32.CloseHandle(snap)
    return out


def get_process_tree_pids(root_pid: int) -> set[int]:
    """Return root_pid plus all living descendant child PIDs (handles Electron, launchers, UWP helpers)."""
    procs = _snapshot_processes()
    children_map: dict[int, list[int]] = {}
    for pid, ppid, _ in procs:
        children_map.setdefault(ppid, []).append(pid)

    result: set[int] = {int(root_pid)}
    stack = [int(root_pid)]
    while stack:
        cur = stack.pop()
        for ch in children_map.get(cur, []):
            if ch not in result:
                result.add(ch)
                stack.append(ch)
    return result


def find_pids_by_name(exe_name: str) -> list[int]:
    """Find running PIDs whose executable name matches (case-insensitive, with or without .exe)."""
    needle = exe_name.strip().lower()
    needle_exe = needle if needle.endswith(".exe") else f"{needle}.exe"
    matches: list[int] = []
    for pid, _, name in _snapshot_processes():
        nl = name.lower()
        if nl == needle or nl == needle_exe:
            matches.append(pid)
    return matches


def is_pid_alive(pid: int) -> bool:
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = wt.DWORD()
        if k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return int(code.value) == STILL_ACTIVE
        return False
    finally:
        k32.CloseHandle(h)


def terminate_process_tree(pids: Iterable[int]) -> list[int]:
    """Safely terminate ONLY the specified PIDs (never kills unrelated instances by image name)."""
    killed: list[int] = []
    for pid in sorted({int(p) for p in pids if p and int(p) > 0}):
        if is_pid_alive(pid):
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10)
            killed.append(pid)
    return killed


# ---------------------------------------------------------------------------
# Window & Control Enumeration
# ---------------------------------------------------------------------------
def enum_all_windows(
    pids: set[int] | None = None,
    min_w: int = 80,
    min_h: int = 40,
    include_minimized: bool = False,
) -> list[dict[str, Any]]:
    """Enumerate visible top-level windows (optionally restricted to a set of PIDs)."""
    fg = int(u32.GetForegroundWindow() or 0)
    items: list[dict[str, Any]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        wpid = wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if pids is not None and int(wpid.value) not in pids:
            return True
        if not u32.IsWindowVisible(hwnd):
            return True
        minimized = bool(u32.IsIconic(hwnd))
        if minimized and not include_minimized:
            return True
        l, t, r, b = get_rect(hwnd)
        w, h = r - l, b - t
        if not minimized and (w < min_w or h < min_h):
            return True
        vl, vt, vr, vb = get_visual_rect(hwnd)
        items.append(
            {
                "hwnd": int(hwnd),
                "pid": int(wpid.value),
                "cls": get_class_name(hwnd),
                "title": get_window_text(hwnd),
                "rect": [l, t, r, b],
                "visual_rect": [vl, vt, vr, vb],
                "w": w,
                "h": h,
                "enabled": bool(u32.IsWindowEnabled(hwnd)),
                "minimized": minimized,
                "foreground": int(hwnd) == fg,
                "owner_hwnd": int(u32.GetWindow(hwnd, GW_OWNER) or 0),
            }
        )
        return True

    u32.EnumWindows(cb, 0)
    return items


def enum_process_windows(root_pid: int, extra_pids: set[int] | None = None, min_w: int = 80, min_h: int = 40) -> list[dict[str, Any]]:
    pids = get_process_tree_pids(root_pid)
    if extra_pids:
        pids |= set(extra_pids)
    return enum_all_windows(pids=pids, min_w=min_w, min_h=min_h)


def select_window(
    pids: set[int] | int,
    hwnd: int | None = None,
    cls: str | None = None,
    title: str | None = None,
    ignore_classes: Iterable[str] = ("TfmSplash", "prgrAlertWndClass"),
) -> dict[str, Any]:
    pid_set = get_process_tree_pids(pids) if isinstance(pids, int) else set(pids)
    wins = enum_all_windows(pids=pid_set)
    if not wins:
        raise RuntimeError(f"Nenhuma janela visivel encontrada para PIDs={sorted(pid_set)}")
    if hwnd is not None:
        for w in wins:
            if w["hwnd"] == int(hwnd):
                return w
        raise RuntimeError(f"Janela hwnd={hwnd} nao encontrada entre janelas visiveis de PIDs={sorted(pid_set)}")
    if cls or title:
        for w in wins:
            cls_ok = True if not cls else cls.lower() in w["cls"].lower()
            tit_ok = True if not title else title.lower() in w["title"].lower()
            if cls_ok and tit_ok:
                return w
        raise RuntimeError(
            f"Janela nao encontrada (cls={cls!r}, title={title!r}). Visiveis: "
            + ", ".join(f"{w['cls']}:{w['title']!r}" for w in wins)
        )
    ignore_l = {c.lower() for c in ignore_classes}
    for w in wins:
        if w["cls"].lower() not in ignore_l:
            return w
    return wins[0]


def list_child_controls(hwnd: int, visible_only: bool = True) -> list[dict[str, Any]]:
    wl, wt_, _, _ = get_rect(hwnd)
    children: list[dict[str, Any]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(ch, _):
        vis = bool(u32.IsWindowVisible(ch))
        if visible_only and not vis:
            return True
        cl, ct, cr, cb_ = get_rect(ch)
        if visible_only and (cr - cl <= 0 or cb_ - ct <= 0):
            return True
        idx = len(children)
        children.append(
            {
                "idx": idx,
                "hwnd": int(ch),
                "vis": vis,
                "enabled": bool(u32.IsWindowEnabled(ch)),
                "cls": get_class_name(ch),
                "text": get_control_text(ch),
                "is_password": is_password_control(ch),
                "rect": [cl, ct, cr, cb_],
                "rel_rect": [cl - wl, ct - wt_, cr - wl, cb_ - wt_],
            }
        )
        return True

    u32.EnumChildWindows(hwnd, cb, 0)
    return children


def dump_uia_tree(hwnd: int, max_depth: int = 4, max_nodes: int = 80) -> list[str]:
    lines: list[str] = []
    try:
        ctrl = auto.ControlFromHandle(hwnd)
    except Exception as exc:  # noqa: BLE001
        return [f"UIA error: {exc}"]

    def walk(node, depth: int):
        if depth > max_depth or len(lines) >= max_nodes:
            return
        try:
            for ch in node.GetChildren():
                if len(lines) >= max_nodes:
                    return
                nm = (ch.Name or "").strip()
                cls = ch.ClassName or ""
                aid = (ch.AutomationId or "").strip()
                r = ch.BoundingRectangle
                aid_part = f" aid={aid!r}" if aid else ""
                lines.append(
                    f"{'  ' * depth}{ch.ControlTypeName} cls={cls!r}{aid_part} name={nm[:60]!r} "
                    f"rect=({r.left},{r.top},{r.right},{r.bottom})"
                )
                walk(ch, depth + 1)
        except Exception:  # noqa: BLE001
            pass

    walk(ctrl, 0)
    return lines


# ---------------------------------------------------------------------------
# Multi-Strategy Window Capture
# ---------------------------------------------------------------------------
def _is_solid_image(img: Image.Image) -> bool:
    ext = img.getextrema()
    return all(lo == hi for lo, hi in ext)


def _bitmap_to_pil(mfc_dc: int, bmp: int, width: int, height: int) -> Image.Image:
    bmi = BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.biWidth = width
    bmi.biHeight = -height
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    buf = ctypes.create_string_buffer(width * height * 4)
    g32.GetDIBits(mfc_dc, bmp, 0, height, buf, ctypes.byref(bmi), 0)
    return Image.frombuffer("RGBA", (width, height), buf, "raw", "BGRA", 0, 1).convert("RGB")


def capture_window_image(
    hwnd: int,
    crop_dwm: bool = True,
    allow_screen_fallback: bool = False,
    prefer_gpu: bool = False,
) -> tuple[bool, str, Image.Image]:
    """Capture hwnd via cascade: PW_RENDERFULLCONTENT -> PrintWindow(0) -> WM_PRINT -> WGC/mss GPU -> BitBlt."""
    if u32.IsIconic(hwnd):
        img = Image.new("RGB", (480, 120), (30, 41, 59))
        draw = ImageDraw.Draw(img)
        draw.text((20, 48), f"Window HWND={hwnd} is minimized (iconic)", fill=(248, 250, 252))
        return False, "minimized", img

    if prefer_gpu:
        from win_gui_agent.capture_wgc import capture_window_gpu

        vrect = get_visual_rect(hwnd) if crop_dwm else get_rect(hwnd)
        gpu_strat, gpu_img = capture_window_gpu(hwnd, vrect)
        if gpu_img is not None and not _is_solid_image(gpu_img):
            return True, gpu_strat, gpu_img

    l, t, r, b = get_rect(hwnd)
    width = max(1, r - l)
    height = max(1, b - t)
    hdc = u32.GetWindowDC(hwnd)
    if not hdc:
        raise RuntimeError(f"GetWindowDC failed for hwnd={hwnd}")
    mfc_dc = g32.CreateCompatibleDC(hdc)
    bmp = g32.CreateCompatibleBitmap(hdc, width, height)
    old_bmp = g32.SelectObject(mfc_dc, bmp)
    strategy = "print_window_full"
    ok = False
    img: Image.Image | None = None
    try:
        # Strategy 1: PW_RENDERFULLCONTENT (works for DWM/WPF/Electron/WinUI/Delphi)
        ok = bool(u32.PrintWindow(hwnd, mfc_dc, 2))
        if ok:
            img = _bitmap_to_pil(mfc_dc, bmp, width, height)

        # Strategy 2: Classic PrintWindow(0) if Strategy 1 failed or yielded solid/black frame
        if not ok or img is None or _is_solid_image(img):
            ok2 = bool(u32.PrintWindow(hwnd, mfc_dc, 0))
            if ok2:
                cand = _bitmap_to_pil(mfc_dc, bmp, width, height)
                if img is None or not _is_solid_image(cand):
                    img = cand
                    ok = True
                    strategy = "print_window_classic"

        # Strategy 3: WM_PRINT fallback for legacy GDI owner-drawn windows
        if not ok or img is None or _is_solid_image(img):
            res = ctypes.c_size_t()
            flags = PRF_CLIENT | PRF_NONCLIENT | PRF_CHILDREN | PRF_ERASEBKGND
            ok3 = bool(u32.SendMessageTimeoutW(hwnd, WM_PRINT, mfc_dc, flags, SMTO_ABORTIFHUNG, 1000, ctypes.byref(res)))
            if ok3:
                cand = _bitmap_to_pil(mfc_dc, bmp, width, height)
                if img is None or not _is_solid_image(cand):
                    img = cand
                    ok = True
                    strategy = "wm_print"

        # Strategy 4: GPU/mss/WGC & BitBlt fallback when PrintWindow yields blank frame (DirectX/OpenGL/Electron GPU)
        if allow_screen_fallback and (not ok or img is None or _is_solid_image(img)):
            from win_gui_agent.capture_wgc import capture_window_gpu

            gpu_strat, gpu_img = capture_window_gpu(hwnd, (l, t, r, b))
            if gpu_img is not None and not _is_solid_image(gpu_img):
                img = gpu_img
                ok = True
                strategy = gpu_strat
            else:
                screen_dc = u32.GetDC(0)
                if screen_dc:
                    try:
                        if g32.BitBlt(mfc_dc, 0, 0, width, height, screen_dc, l, t, SRCCOPY):
                            cand = _bitmap_to_pil(mfc_dc, bmp, width, height)
                            if img is None or not _is_solid_image(cand):
                                img = cand
                                ok = True
                                strategy = "bitblt_screen"
                    finally:
                        u32.ReleaseDC(0, screen_dc)

        if img is None:
            img = _bitmap_to_pil(mfc_dc, bmp, width, height)
    finally:
        g32.SelectObject(mfc_dc, old_bmp)
        g32.DeleteObject(bmp)
        g32.DeleteDC(mfc_dc)
        u32.ReleaseDC(hwnd, hdc)

    # Optionally trim DWM invisible drop-shadow padding so frame bounds match visual window
    if crop_dwm:
        vl, vt, vr, vb = get_visual_rect(hwnd)
        dx1, dy1 = max(0, vl - l), max(0, vt - t)
        dx2, dy2 = min(width, vr - l), min(height, vb - t)
        if dx2 > dx1 + 4 and dy2 > dy1 + 4 and (dx1 > 0 or dy1 > 0 or dx2 < width or dy2 < height):
            img = img.crop((dx1, dy1, dx2, dy2))

    return ok, strategy, img


def capture_window_png(
    hwnd: int,
    out_path: pathlib.Path,
    crop_dwm: bool = True,
    allow_screen_fallback: bool = False,
    prefer_gpu: bool = False,
) -> tuple[bool, str, list[list[int]], Image.Image]:
    ok, strategy, img = capture_window_image(
        hwnd, crop_dwm=crop_dwm, allow_screen_fallback=allow_screen_fallback, prefer_gpu=prefer_gpu
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    ext = [list(pair) for pair in img.getextrema()]
    return ok, strategy, ext, img


def capture_placeholder_frame(status_text: str = "WinGuiAgent: aguardando inicio da sessao...") -> bytes:
    """Return a clean dark JPEG frame when no target window is visible yet."""
    img = Image.new("RGB", (720, 420), (15, 23, 42))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 700, 400], outline=(51, 65, 85), width=2)
    draw.text((48, 195), status_text, fill=(148, 163, 184))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def capture_composite_frame(
    pids: set[int] | int,
    max_w: int = 1080,
    last_click: dict[str, Any] | None = None,
    overlay_elements: list[dict[str, Any]] | None = None,
) -> bytes | None:
    """Compose all visible process-tree windows in Z-order onto one JPEG frame with optional markers."""
    pid_set = get_process_tree_pids(pids) if isinstance(pids, int) else set(pids)
    wins = enum_all_windows(pids=pid_set, min_w=30, min_h=20)
    if not wins:
        return None

    min_l = min(w["visual_rect"][0] for w in wins)
    min_t = min(w["visual_rect"][1] for w in wins)
    max_r = max(w["visual_rect"][2] for w in wins)
    max_b = max(w["visual_rect"][3] for w in wins)
    cw = max(1, max_r - min_l)
    ch = max(1, max_b - min_t)
    if cw > 4096 or ch > 4096:
        primary = wins[0]
        min_l, min_t, max_r, max_b = primary["visual_rect"]
        cw = max(1, max_r - min_l)
        ch = max(1, max_b - min_t)

    canvas = Image.new("RGB", (cw, ch), (15, 23, 42))
    for w in reversed(wins):
        l, t, r, b = w["visual_rect"]
        if r - l <= 0 or b - t <= 0:
            continue
        try:
            _, _, wimg = capture_window_image(w["hwnd"], crop_dwm=True)
            canvas.paste(wimg, (l - min_l, t - min_t))
        except Exception:  # noqa: BLE001
            continue

    draw = ImageDraw.Draw(canvas)
    if overlay_elements:
        for el in overlay_elements:
            rect = el.get("rect")
            if not rect or len(rect) != 4:
                continue
            x1, y1, x2, y2 = rect[0] - min_l, rect[1] - min_t, rect[2] - min_l, rect[3] - min_t
            if x2 <= x1 or y2 <= y1:
                continue
            draw.rectangle([x1, y1, x2, y2], outline=(56, 189, 248), width=2)
            tag = str(el.get("ref", ""))
            if tag:
                tw = max(18, len(tag) * 7 + 6)
                draw.rectangle([x1, max(0, y1 - 14), x1 + tw, max(14, y1)], fill=(2, 132, 199))
                draw.text((x1 + 3, max(1, y1 - 13)), tag, fill=(255, 255, 255))

    if last_click and last_click.get("screen_xy") and (time.time() - float(last_click.get("ts", 0))) <= 3.0:
        sx, sy = last_click["screen_xy"]
        rx, ry = sx - min_l, sy - min_t
        if 0 <= rx < cw and 0 <= ry < ch:
            draw.ellipse([rx - 14, ry - 14, rx + 14, ry + 14], outline=(239, 68, 68), width=3)
            draw.ellipse([rx - 5, ry - 5, rx + 5, ry + 5], fill=(249, 115, 22))

    if max_w > 0 and cw > max_w:
        new_h = max(1, int(round(ch * (max_w / cw))))
        canvas = canvas.resize((max_w, new_h), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Focus, Child Resolution, SendInput & Win32 Input Primitives
# ---------------------------------------------------------------------------
def focus_window_control(hwnd: int) -> None:
    """Attach thread input briefly so SetFocus works reliably even inside an isolated desktop."""
    wpid = wt.DWORD()
    target_tid = u32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
    cur_tid = k32.GetCurrentThreadId()
    attached = False
    if target_tid and cur_tid and target_tid != cur_tid:
        attached = bool(u32.AttachThreadInput(cur_tid, target_tid, True))
    try:
        u32.SetFocus(hwnd)
        u32.PostMessageW(hwnd, WM_SETFOCUS, 0, 0)
    finally:
        if attached:
            u32.AttachThreadInput(cur_tid, target_tid, False)


def resolve_deepest_child_at_screen_point(parent_hwnd: int, screen_x: int, screen_y: int) -> tuple[int, int, int]:
    """Given absolute screen (x, y), find deepest child HWND under parent_hwnd and its client (cx, cy)."""
    cur = int(parent_hwnd)
    for _ in range(12):
        pt_cli = wt.POINT(int(screen_x), int(screen_y))
        u32.ScreenToClient(cur, ctypes.byref(pt_cli))
        nxt = u32.ChildWindowFromPointEx(cur, pt_cli, CWP_SKIPINVISIBLE | CWP_SKIPDISABLED)
        if not nxt or int(nxt) == cur:
            return cur, int(pt_cli.x), int(pt_cli.y)
        cur = int(nxt)

    pt_cli = wt.POINT(int(screen_x), int(screen_y))
    u32.ScreenToClient(cur, ctypes.byref(pt_cli))
    return cur, int(pt_cli.x), int(pt_cli.y)


def resolve_deepest_child_at_window_point(
    parent_hwnd: int, rel_x: int, rel_y: int, use_visual_rect: bool = True
) -> tuple[int, int, int, int, int]:
    """Resolve point relative to parent window top-left -> (child_hwnd, client_x, client_y, screen_x, screen_y)."""
    pl, pt, _, _ = get_visual_rect(parent_hwnd) if use_visual_rect else get_rect(parent_hwnd)
    sx, sy = pl + int(rel_x), pt + int(rel_y)
    ch, cx, cy = resolve_deepest_child_at_screen_point(parent_hwnd, sx, sy)
    return ch, cx, cy, sx, sy


def _send_mouse_input_abs(screen_x: int, screen_y: int, flags: int, mouse_data: int = 0) -> None:
    vx = u32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = u32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = max(1, u32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    vh = max(1, u32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    ax = int(round(((screen_x - vx) * 65535) / max(1, vw - 1)))
    ay = int(round(((screen_y - vy) * 65535) / max(1, vh - 1)))
    inp = INPUT(
        type=INPUT_MOUSE,
        u=_INPUT_UNION(
            mi=MOUSEINPUT(
                dx=ax,
                dy=ay,
                mouseData=mouse_data & 0xFFFFFFFF,
                dwFlags=flags | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )
    u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _post_mouse_click(
    target_hwnd: int,
    client_x: int,
    client_y: int,
    double: bool = False,
    right: bool = False,
    middle: bool = False,
) -> None:
    lp = _make_lparam(client_x, client_y)
    # Pre-hover so hover-aware controls (Win32, Delphi SpeedButton, DevExpress, WinForms) enter hot state
    u32.PostMessageW(target_hwnd, WM_MOUSEMOVE, 0, lp)
    time.sleep(0.015)
    if right:
        u32.PostMessageW(target_hwnd, WM_RBUTTONDOWN, MK_RBUTTON, lp)
        time.sleep(0.03)
        u32.PostMessageW(target_hwnd, WM_RBUTTONUP, 0, lp)
        return
    if middle:
        u32.PostMessageW(target_hwnd, WM_MBUTTONDOWN, MK_MBUTTON, lp)
        time.sleep(0.03)
        u32.PostMessageW(target_hwnd, WM_MBUTTONUP, 0, lp)
        return
    u32.PostMessageW(target_hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lp)
    time.sleep(0.03)
    u32.PostMessageW(target_hwnd, WM_LBUTTONUP, 0, lp)
    if double:
        time.sleep(0.05)
        u32.PostMessageW(target_hwnd, WM_LBUTTONDBLCLK, MK_LBUTTON, lp)
        time.sleep(0.03)
        u32.PostMessageW(target_hwnd, WM_LBUTTONUP, 0, lp)


def click_at_screen(
    parent_hwnd: int,
    screen_x: int,
    screen_y: int,
    double: bool = False,
    right: bool = False,
    middle: bool = False,
    input_mode: str = "background",
) -> dict[str, Any]:
    """Click at absolute screen coordinates via background PostMessageW or foreground SendInput."""
    target_hwnd, cx, cy = resolve_deepest_child_at_screen_point(parent_hwnd, screen_x, screen_y)
    if input_mode == "foreground":
        u32.SetForegroundWindow(parent_hwnd)
        time.sleep(0.05)
        _send_mouse_input_abs(screen_x, screen_y, MOUSEEVENTF_MOVE)
        if right:
            _send_mouse_input_abs(screen_x, screen_y, MOUSEEVENTF_RIGHTDOWN)
            time.sleep(0.03)
            _send_mouse_input_abs(screen_x, screen_y, MOUSEEVENTF_RIGHTUP)
        elif middle:
            _send_mouse_input_abs(screen_x, screen_y, MOUSEEVENTF_MIDDLEDOWN)
            time.sleep(0.03)
            _send_mouse_input_abs(screen_x, screen_y, MOUSEEVENTF_MIDDLEUP)
        else:
            _send_mouse_input_abs(screen_x, screen_y, MOUSEEVENTF_LEFTDOWN)
            time.sleep(0.03)
            _send_mouse_input_abs(screen_x, screen_y, MOUSEEVENTF_LEFTUP)
            if double:
                time.sleep(0.05)
                _send_mouse_input_abs(screen_x, screen_y, MOUSEEVENTF_LEFTDOWN)
                time.sleep(0.03)
                _send_mouse_input_abs(screen_x, screen_y, MOUSEEVENTF_LEFTUP)
        return {
            "method": "foreground_sendinput",
            "target_hwnd": target_hwnd,
            "cls": get_class_name(target_hwnd),
            "client_xy": [cx, cy],
            "screen_xy": [screen_x, screen_y],
        }

    focus_window_control(target_hwnd)
    _post_mouse_click(target_hwnd, cx, cy, double=double, right=right, middle=middle)
    return {
        "method": "win32_post_click",
        "target_hwnd": target_hwnd,
        "cls": get_class_name(target_hwnd),
        "client_xy": [cx, cy],
        "screen_xy": [screen_x, screen_y],
    }


def bm_click_timeout(hwnd: int, timeout_ms: int = 500) -> bool:
    """Safe non-blocking BM_CLICK via SendMessageTimeoutW (prevents modal dialog deadlocks)."""
    res = ctypes.c_size_t()
    return bool(u32.SendMessageTimeoutW(hwnd, BM_CLICK, 0, 0, SMTO_ABORTIFHUNG, timeout_ms, ctypes.byref(res)))


def hover_at_screen(parent_hwnd: int, screen_x: int, screen_y: int, input_mode: str = "background") -> dict[str, Any]:
    target_hwnd, cx, cy = resolve_deepest_child_at_screen_point(parent_hwnd, screen_x, screen_y)
    if input_mode == "foreground":
        u32.SetForegroundWindow(parent_hwnd)
        _send_mouse_input_abs(screen_x, screen_y, MOUSEEVENTF_MOVE)
        return {"method": "foreground_hover", "target_hwnd": target_hwnd, "screen_xy": [screen_x, screen_y]}
    u32.PostMessageW(target_hwnd, WM_MOUSEMOVE, 0, _make_lparam(cx, cy))
    return {"method": "win32_post_hover", "target_hwnd": target_hwnd, "client_xy": [cx, cy], "screen_xy": [screen_x, screen_y]}


def drag_between_screen(
    parent_hwnd: int,
    sx1: int,
    sy1: int,
    sx2: int,
    sy2: int,
    steps: int = 12,
    duration_s: float = 0.25,
    right: bool = False,
    input_mode: str = "background",
) -> dict[str, Any]:
    steps = max(2, int(steps))
    sleep_step = max(0.005, float(duration_s) / steps)
    target_hwnd, cx1, cy1 = resolve_deepest_child_at_screen_point(parent_hwnd, sx1, sy1)
    pt2 = wt.POINT(int(sx2), int(sy2))
    u32.ScreenToClient(target_hwnd, ctypes.byref(pt2))
    cx2, cy2 = int(pt2.x), int(pt2.y)

    if input_mode == "foreground":
        u32.SetForegroundWindow(parent_hwnd)
        time.sleep(0.05)
        down_f = MOUSEEVENTF_RIGHTDOWN if right else MOUSEEVENTF_LEFTDOWN
        up_f = MOUSEEVENTF_RIGHTUP if right else MOUSEEVENTF_LEFTUP
        _send_mouse_input_abs(sx1, sy1, MOUSEEVENTF_MOVE)
        _send_mouse_input_abs(sx1, sy1, down_f)
        for i in range(1, steps + 1):
            ix = int(round(sx1 + (sx2 - sx1) * (i / steps)))
            iy = int(round(sy1 + (sy2 - sy1) * (i / steps)))
            _send_mouse_input_abs(ix, iy, MOUSEEVENTF_MOVE)
            time.sleep(sleep_step)
        _send_mouse_input_abs(sx2, sy2, up_f)
        return {"method": "foreground_drag", "target_hwnd": target_hwnd, "from": [sx1, sy1], "to": [sx2, sy2]}

    down_msg = WM_RBUTTONDOWN if right else WM_LBUTTONDOWN
    up_msg = WM_RBUTTONUP if right else WM_LBUTTONUP
    btn_flag = MK_RBUTTON if right else MK_LBUTTON
    focus_window_control(target_hwnd)
    u32.PostMessageW(target_hwnd, down_msg, btn_flag, _make_lparam(cx1, cy1))
    for i in range(1, steps + 1):
        ix = int(round(cx1 + (cx2 - cx1) * (i / steps)))
        iy = int(round(cy1 + (cy2 - cy1) * (i / steps)))
        u32.PostMessageW(target_hwnd, WM_MOUSEMOVE, btn_flag, _make_lparam(ix, iy))
        time.sleep(sleep_step)
    u32.PostMessageW(target_hwnd, up_msg, 0, _make_lparam(cx2, cy2))
    return {"method": "win32_post_drag", "target_hwnd": target_hwnd, "from": [sx1, sy1], "to": [sx2, sy2]}


def scroll_at_screen(
    parent_hwnd: int,
    delta_notches: int,
    screen_x: int | None = None,
    screen_y: int | None = None,
    horizontal: bool = False,
    input_mode: str = "background",
) -> dict[str, Any]:
    """Scroll vertically or horizontally (positive = up/right, negative = down/left)."""
    if screen_x is None or screen_y is None:
        screen_x, screen_y = center_screen_xy(parent_hwnd)
    target_hwnd, _, _ = resolve_deepest_child_at_screen_point(parent_hwnd, screen_x, screen_y)
    wheel_val = int(delta_notches) * WHEEL_DELTA

    if input_mode == "foreground":
        u32.SetForegroundWindow(parent_hwnd)
        _send_mouse_input_abs(screen_x, screen_y, MOUSEEVENTF_MOVE)
        flag = MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL
        _send_mouse_input_abs(screen_x, screen_y, flag, mouse_data=wheel_val)
        return {
            "method": "foreground_scroll",
            "target_hwnd": target_hwnd,
            "delta": delta_notches,
            "horizontal": horizontal,
            "screen_xy": [screen_x, screen_y],
        }

    # Note: WM_MOUSEWHEEL lParam uses SCREEN coordinates per Win32 spec
    msg = WM_MOUSEHWHEEL if horizontal else WM_MOUSEWHEEL
    wparam = ((wheel_val & 0xFFFF) << 16)
    lparam = _make_lparam(screen_x, screen_y)
    focus_window_control(target_hwnd)
    u32.PostMessageW(target_hwnd, msg, wparam, lparam)
    return {
        "method": "win32_post_scroll",
        "target_hwnd": target_hwnd,
        "delta": delta_notches,
        "horizontal": horizontal,
        "screen_xy": [screen_x, screen_y],
    }


# ---------------------------------------------------------------------------
# Key Chords & Text Input
# ---------------------------------------------------------------------------
def parse_key_chord(key_spec: str) -> tuple[list[str], int, str]:
    """Parse key or chord like 'CTRL+SHIFT+S', 'ALT+F4', 'ENTER', '^A' -> (modifiers, vk, main_key)."""
    raw = key_spec.strip()
    if not raw:
        raise ValueError("Tecla vazia.")
    if raw.startswith("^") and len(raw) == 2:
        raw = f"CTRL+{raw[1]}"
    parts = [p.strip().upper() for p in raw.split("+") if p.strip()]
    if not parts:
        raise ValueError(f"Tecla invalida: {key_spec!r}")

    mods: list[str] = []
    for p in parts[:-1]:
        if p in ("CTRL", "CONTROL"):
            if "CTRL" not in mods:
                mods.append("CTRL")
        elif p == "SHIFT":
            if "SHIFT" not in mods:
                mods.append("SHIFT")
        elif p == "ALT":
            if "ALT" not in mods:
                mods.append("ALT")
        elif p in ("WIN", "META"):
            if "WIN" not in mods:
                mods.append("WIN")
        else:
            raise ValueError(f"Modificador nao suportado em {key_spec!r}: {p!r}")

    main = parts[-1]
    vk = VK_MAP.get(main)
    if vk is None and len(main) == 1:
        vk = ord(main)
    if vk is None:
        raise ValueError(f"Tecla nao suportada: {key_spec!r}")
    return mods, vk, main


def _send_key_input_vk(vk: int, key_up: bool = False) -> None:
    inp = INPUT(
        type=INPUT_KEYBOARD,
        u=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP if key_up else 0, time=0, dwExtraInfo=0)),
    )
    u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _send_unicode_text_sendinput(text: str) -> None:
    for ch in text:
        code = ord(ch)
        down = INPUT(type=INPUT_KEYBOARD, u=_INPUT_UNION(ki=KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)))
        up = INPUT(
            type=INPUT_KEYBOARD,
            u=_INPUT_UNION(ki=KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)),
        )
        u32.SendInput(1, ctypes.byref(down), ctypes.sizeof(INPUT))
        u32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))
        time.sleep(0.008)


def send_key(target_hwnd: int, key: str, input_mode: str = "background") -> dict[str, Any]:
    """Send a single key or modifier chord (e.g. ENTER, CTRL+S, ALT+F4, SHIFT+TAB)."""
    mods, vk, main = parse_key_chord(key)
    norm_key = "+".join([*mods, main])

    if get_class_name(target_hwnd) != "#32768":
        focus_window_control(target_hwnd)

    # Fast reliable Win32 edit shortcuts in background mode
    if input_mode != "foreground" and mods == ["CTRL"]:
        res = ctypes.c_size_t()
        if main == "A":
            u32.SendMessageTimeoutW(target_hwnd, EM_SETSEL, 0, -1, SMTO_ABORTIFHUNG, 500, ctypes.byref(res))
            return {"key": norm_key, "vk": vk, "target_hwnd": target_hwnd, "method": "EM_SETSEL"}
        if main == "C":
            u32.SendMessageTimeoutW(target_hwnd, WM_COPY, 0, 0, SMTO_ABORTIFHUNG, 500, ctypes.byref(res))
            return {"key": norm_key, "vk": vk, "target_hwnd": target_hwnd, "method": "WM_COPY"}
        if main == "V":
            u32.SendMessageTimeoutW(target_hwnd, WM_PASTE, 0, 0, SMTO_ABORTIFHUNG, 500, ctypes.byref(res))
            return {"key": norm_key, "vk": vk, "target_hwnd": target_hwnd, "method": "WM_PASTE"}
        if main == "X":
            u32.SendMessageTimeoutW(target_hwnd, WM_CUT, 0, 0, SMTO_ABORTIFHUNG, 500, ctypes.byref(res))
            return {"key": norm_key, "vk": vk, "target_hwnd": target_hwnd, "method": "WM_CUT"}
        if main == "Z":
            u32.SendMessageTimeoutW(target_hwnd, WM_UNDO, 0, 0, SMTO_ABORTIFHUNG, 500, ctypes.byref(res))
            return {"key": norm_key, "vk": vk, "target_hwnd": target_hwnd, "method": "WM_UNDO"}

    if input_mode == "foreground":
        u32.SetForegroundWindow(target_hwnd)
        time.sleep(0.03)
        for m in mods:
            _send_key_input_vk(MODIFIER_VKS[m], key_up=False)
        _send_key_input_vk(vk, key_up=False)
        time.sleep(0.02)
        _send_key_input_vk(vk, key_up=True)
        for m in reversed(mods):
            _send_key_input_vk(MODIFIER_VKS[m], key_up=True)
        return {"key": norm_key, "vk": vk, "modifiers": mods, "target_hwnd": target_hwnd, "method": "foreground_sendinput"}

    # Isolated background messaging
    if mods == ["ALT"] and main == "F4":
        u32.PostMessageW(target_hwnd, WM_CLOSE, 0, 0)
        return {"key": norm_key, "vk": vk, "target_hwnd": target_hwnd, "method": "WM_CLOSE"}

    use_sys = "ALT" in mods
    down_msg = WM_SYSKEYDOWN if use_sys else WM_KEYDOWN
    up_msg = WM_SYSKEYUP if use_sys else WM_KEYUP
    alt_bit = 0x20000000 if use_sys else 0

    for m in mods:
        u32.PostMessageW(target_hwnd, WM_KEYDOWN, MODIFIER_VKS[m], 0)
    u32.PostMessageW(target_hwnd, down_msg, vk, alt_bit)
    time.sleep(0.02)
    u32.PostMessageW(target_hwnd, up_msg, vk, 0xC0000001 | alt_bit)
    for m in reversed(mods):
        u32.PostMessageW(target_hwnd, WM_KEYUP, MODIFIER_VKS[m], 0xC0000001)

    return {"key": norm_key, "vk": vk, "modifiers": mods, "target_hwnd": target_hwnd, "method": "PostMessageW"}


def type_into(
    target_hwnd: int,
    text: str,
    clear: bool = True,
    mode: str = "auto",
    press_enter: bool = False,
    uia_node: Any = None,
    screen_xy: list[int] | None = None,
) -> dict[str, Any]:
    """Type text into a control using auto/char/settext/uia/sendinput strategies."""
    # Mode UIA (works great on WPF / WinUI / Electron / UWP controls that expose ValuePattern)
    if mode == "uia" or (mode == "auto" and uia_node is not None and not target_hwnd):
        if uia_node is None and target_hwnd:
            try:
                uia_node = auto.ControlFromHandle(target_hwnd)
            except Exception:  # noqa: BLE001
                uia_node = None
        if uia_node is not None:
            try:
                vp = uia_node.GetValuePattern()
                if vp is not None:
                    final_text = text if clear else (str(vp.Value or "") + text)
                    vp.SetValue(final_text)
                    if press_enter and target_hwnd:
                        time.sleep(0.04)
                        send_key(target_hwnd, "ENTER")
                    return {
                        "target_hwnd": int(target_hwnd or 0),
                        "cls": get_class_name(target_hwnd) if target_hwnd else (uia_node.ClassName or ""),
                        "mode": "uia_value_pattern",
                        "chars_sent": len(text),
                        "enter": press_enter,
                        "screen_xy": screen_xy or (center_screen_xy(target_hwnd) if target_hwnd else None),
                    }
            except Exception:  # noqa: BLE001
                if mode == "uia":
                    raise

    if not target_hwnd:
        raise RuntimeError("Target control has no valid HWND for typing.")

    r = get_rect(target_hwnd)
    sx, sy = screen_xy if screen_xy else [(r[0] + r[2]) // 2, (r[1] + r[3]) // 2]

    if mode == "sendinput":
        click_at_screen(target_hwnd, sx, sy, input_mode="foreground")
        time.sleep(0.05)
        if clear:
            send_key(target_hwnd, "CTRL+A", input_mode="foreground")
            send_key(target_hwnd, "BACK", input_mode="foreground")
            time.sleep(0.03)
        _send_unicode_text_sendinput(text)
        if press_enter:
            time.sleep(0.04)
            send_key(target_hwnd, "ENTER", input_mode="foreground")
        return {
            "target_hwnd": target_hwnd,
            "cls": get_class_name(target_hwnd),
            "mode": "sendinput",
            "chars_sent": len(text),
            "enter": press_enter,
            "screen_xy": [sx, sy],
        }

    pt = wt.POINT(sx, sy)
    u32.ScreenToClient(target_hwnd, ctypes.byref(pt))
    _post_mouse_click(target_hwnd, pt.x, pt.y, double=False)
    time.sleep(0.05)
    focus_window_control(target_hwnd)

    if clear:
        res = ctypes.c_size_t()
        u32.SendMessageTimeoutW(target_hwnd, EM_SETSEL, 0, -1, SMTO_ABORTIFHUNG, 1000, ctypes.byref(res))
        u32.PostMessageW(target_hwnd, WM_KEYDOWN, VK_MAP["BACK"], 0)
        u32.PostMessageW(target_hwnd, WM_KEYUP, VK_MAP["BACK"], 0xC0000001)
        time.sleep(0.03)

    actual_mode = "settext" if mode == "settext" else "char"
    if actual_mode == "settext":
        buf = ctypes.create_unicode_buffer(text)
        res = ctypes.c_size_t()
        u32.SendMessageTimeoutW(
            target_hwnd, WM_SETTEXT, 0, ctypes.addressof(buf), SMTO_ABORTIFHUNG, 2000, ctypes.byref(res)
        )
    else:
        for ch in text:
            if ch == "\n":
                u32.PostMessageW(target_hwnd, WM_KEYDOWN, VK_MAP["ENTER"], 0)
                u32.PostMessageW(target_hwnd, WM_KEYUP, VK_MAP["ENTER"], 0xC0000001)
            else:
                u32.PostMessageW(target_hwnd, WM_CHAR, ord(ch), 0)
            time.sleep(0.01)

    if press_enter:
        time.sleep(0.04)
        send_key(target_hwnd, "ENTER")

    return {
        "target_hwnd": target_hwnd,
        "cls": get_class_name(target_hwnd),
        "mode": actual_mode,
        "chars_sent": len(text),
        "enter": press_enter,
        "screen_xy": [sx, sy],
    }


# ---------------------------------------------------------------------------
# Window Management (Resize / Move / Maximize / Minimize / Restore / Close)
# ---------------------------------------------------------------------------
def manage_window(
    hwnd: int,
    action: str,
    x: int | None = None,
    y: int | None = None,
    w: int | None = None,
    h: int | None = None,
) -> dict[str, Any]:
    act = action.strip().lower()
    l, t, r, b = get_rect(hwnd)
    cur_w, cur_h = r - l, b - t
    if act == "maximize":
        u32.ShowWindow(hwnd, SW_SHOWMAXIMIZED)
    elif act == "minimize":
        u32.ShowWindow(hwnd, SW_SHOWMINIMIZED)
    elif act == "restore":
        u32.ShowWindow(hwnd, SW_RESTORE)
    elif act == "focus":
        u32.ShowWindow(hwnd, SW_RESTORE)
        u32.SetForegroundWindow(hwnd)
        focus_window_control(hwnd)
    elif act == "close":
        u32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    elif act in ("move", "resize", "bounds"):
        nx = l if x is None else int(x)
        ny = t if y is None else int(y)
        nw = cur_w if w is None else max(100, int(w))
        nh = cur_h if h is None else max(80, int(h))
        u32.ShowWindow(hwnd, SW_SHOWNORMAL)
        u32.MoveWindow(hwnd, nx, ny, nw, nh, True)
    else:
        raise ValueError(
            f"Acao de janela desconhecida: {action!r}. Use maximize, minimize, restore, focus, close, move, resize ou bounds."
        )
    time.sleep(0.15)
    nl, nt, nr, nb = get_rect(hwnd)
    return {
        "action": act,
        "hwnd": hwnd,
        "rect": [nl, nt, nr, nb],
        "w": nr - nl,
        "h": nb - nt,
    }


# ---------------------------------------------------------------------------
# Menu Inspection & Invocation (Win32 HMENU + #32768 Popup + UIA Menu Fallback)
# ---------------------------------------------------------------------------
def _enum_pids_windows_by_cls(pids: set[int], target_cls: str) -> list[int]:
    hwnds: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        wpid = wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if int(wpid.value) in pids and get_class_name(hwnd) == target_cls:
            hwnds.append(int(hwnd))
        return True

    u32.EnumWindows(cb, 0)
    return hwnds


def _walk_hmenu(hmenu: int, prefix: str = "", out: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    if out is None:
        out = []
    if not hmenu:
        return out
    count = u32.GetMenuItemCount(hmenu)
    for pos in range(max(0, count)):
        buf = ctypes.create_unicode_buffer(256)
        n = u32.GetMenuStringW(hmenu, pos, buf, 256, MF_BYPOSITION)
        raw_label = buf.value if n > 0 else ""
        label = raw_label.replace("&", "").split("\t", 1)[0].strip()
        if not label:
            continue
        path = f"{prefix} > {label}" if prefix else label
        state = u32.GetMenuState(hmenu, pos, MF_BYPOSITION)
        enabled = not bool(state & (MF_GRAYED | MF_DISABLED))
        sub = u32.GetSubMenu(hmenu, pos)
        item_id = int(u32.GetMenuItemID(hmenu, pos))
        if sub:
            out.append({"path": path, "label": label, "id": None, "enabled": enabled, "has_submenu": True, "source": "hmenu"})
            _walk_hmenu(sub, prefix=path, out=out)
        else:
            out.append({"path": path, "label": label, "id": item_id, "enabled": enabled, "has_submenu": False, "source": "hmenu"})
    return out


def _list_uia_menu_items(hwnd: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        root = auto.ControlFromHandle(hwnd)
        for ch in root.GetChildren():
            if ch.ControlTypeName in ("MenuBarControl", "MenuControl"):
                for mi in ch.GetChildren():
                    nm = (mi.Name or "").strip()
                    if nm:
                        items.append(
                            {
                                "path": nm,
                                "label": nm,
                                "id": None,
                                "enabled": bool(mi.IsEnabled),
                                "has_submenu": False,
                                "source": "uia",
                            }
                        )
    except Exception:  # noqa: BLE001
        pass
    return items


def list_menu_items(hwnd: int) -> list[dict[str, Any]]:
    """Enumerate Win32 HMENU items for #32768 popup or window MainMenu, falling back to UIA MenuBar."""
    cls = get_class_name(hwnd)
    if cls == "#32768":
        res = ctypes.c_size_t()
        ok = u32.SendMessageTimeoutW(hwnd, MN_GETHMENU, 0, 0, SMTO_ABORTIFHUNG, 1500, ctypes.byref(res))
        hmenu = int(res.value) if ok else 0
    else:
        hmenu = int(u32.GetMenu(hwnd) or 0)
    items = _walk_hmenu(hmenu)
    if items:
        return items
    return _list_uia_menu_items(hwnd)


def match_menu_item(items: list[dict[str, Any]], path: str) -> dict[str, Any]:
    """Find a clickable menu item by exact or partial normalized path."""
    needle = " > ".join(norm_label(part) for part in path.split(">") if part.strip())
    if not needle:
        raise ValueError("Caminho do menu vazio.")
    actionable = [
        it
        for it in items
        if not it.get("has_submenu")
        and (it.get("source") == "uia" or it.get("id") not in (None, 0xFFFFFFFF, -1))
    ]
    for it in actionable:
        if norm_label(it["path"]) == needle:
            return it
    for it in actionable:
        if norm_label(it["label"]) == needle:
            return it
    for it in actionable:
        if needle in norm_label(it["path"]):
            return it
    raise RuntimeError(
        f"Item de menu {path!r} nao encontrado. Disponiveis: {[it['path'] for it in actionable[:25]]}"
    )


def invoke_menu_item(pids: set[int] | int, hwnd: int, path: str) -> dict[str, Any]:
    """Invoke a Win32/Delphi menu item by WM_COMMAND or fallback to UIA MenuItem Expand/Invoke."""
    pid_set = get_process_tree_pids(pids) if isinstance(pids, int) else set(pids)
    items = list_menu_items(hwnd)
    item = match_menu_item(items, path)
    if not item["enabled"]:
        raise RuntimeError(f"Item de menu desabilitado: {item['path']!r}")

    if item.get("source") == "uia":
        root = auto.ControlFromHandle(hwnd)
        parts = [norm_label(p) for p in path.split(">") if p.strip()]
        cur = root
        for part in parts:
            found = None
            for node in cur.GetChildren():
                if node.ControlTypeName in ("MenuBarControl", "MenuControl"):
                    for mi in node.GetChildren():
                        if norm_label(mi.Name or "") == part:
                            found = mi
                            break
                elif norm_label(node.Name or "") == part:
                    found = node
                if found:
                    break
            if not found:
                raise RuntimeError(f"Item UIA de menu nao encontrado: {part!r}")
            try:
                found.GetExpandCollapsePattern().Expand()
                time.sleep(0.15)
            except Exception:  # noqa: BLE001
                found.GetInvokePattern().Invoke()
            cur = found
        return {"method": "uia_menu", "source_cls": get_class_name(hwnd), "item": item}

    cls = get_class_name(hwnd)
    targets: list[int] = []
    if cls == "#32768":
        owner = int(u32.GetWindow(hwnd, GW_OWNER) or 0)
        util_wins = _enum_pids_windows_by_cls(pid_set, "TPUtilWindow")
        for candidate in [*util_wins, owner]:
            if candidate and candidate not in targets:
                targets.append(candidate)
        u32.PostMessageW(hwnd, WM_KEYDOWN, VK_MAP["ESC"], 0)
        u32.PostMessageW(hwnd, WM_KEYUP, VK_MAP["ESC"], 0xC0000001)
        time.sleep(0.08)
    else:
        targets = [hwnd]

    for tgt in targets:
        u32.PostMessageW(tgt, WM_COMMAND, int(item["id"]), 0)

    return {
        "method": "win32_wm_command",
        "source_cls": cls,
        "item": item,
        "targets": targets,
    }
