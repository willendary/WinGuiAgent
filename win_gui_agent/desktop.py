# -*- coding: utf-8 -*-
"""Managed isolated Windows Desktop (CreateDesktopW + CreateProcessW lpDesktop + SetThreadDesktop)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import uuid
from typing import Any

u32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32

GENERIC_ALL = 0x10000000
UOI_NAME = 2
CREATE_UNICODE_ENVIRONMENT = 0x00000400

u32.CreateDesktopW.argtypes = [
    wt.LPCWSTR,
    wt.LPCWSTR,
    ctypes.c_void_p,
    wt.DWORD,
    wt.DWORD,
    ctypes.c_void_p,
]
u32.CreateDesktopW.restype = wt.HANDLE
u32.CloseDesktop.argtypes = [wt.HANDLE]
u32.CloseDesktop.restype = wt.BOOL
u32.GetThreadDesktop.argtypes = [wt.DWORD]
u32.GetThreadDesktop.restype = wt.HANDLE
u32.SetThreadDesktop.argtypes = [wt.HANDLE]
u32.SetThreadDesktop.restype = wt.BOOL
u32.GetUserObjectInformationW.argtypes = [
    wt.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wt.DWORD,
    ctypes.POINTER(wt.DWORD),
]
u32.GetUserObjectInformationW.restype = wt.BOOL


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("lpReserved", wt.LPWSTR),
        ("lpDesktop", wt.LPWSTR),
        ("lpTitle", wt.LPWSTR),
        ("dwX", wt.DWORD),
        ("dwY", wt.DWORD),
        ("dwXSize", wt.DWORD),
        ("dwYSize", wt.DWORD),
        ("dwXCountChars", wt.DWORD),
        ("dwYCountChars", wt.DWORD),
        ("dwFillAttribute", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("wShowWindow", wt.WORD),
        ("cbReserved2", wt.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
        ("hStdInput", wt.HANDLE),
        ("hStdOutput", wt.HANDLE),
        ("hStdError", wt.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wt.HANDLE),
        ("hThread", wt.HANDLE),
        ("dwProcessId", wt.DWORD),
        ("dwThreadId", wt.DWORD),
    ]


k32.CreateProcessW.argtypes = [
    wt.LPCWSTR,
    wt.LPWSTR,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wt.BOOL,
    wt.DWORD,
    ctypes.c_void_p,
    wt.LPCWSTR,
    ctypes.POINTER(STARTUPINFOW),
    ctypes.POINTER(PROCESS_INFORMATION),
]
k32.CreateProcessW.restype = wt.BOOL
k32.GetCurrentThreadId.argtypes = []
k32.GetCurrentThreadId.restype = wt.DWORD
k32.CloseHandle.argtypes = [wt.HANDLE]
k32.CloseHandle.restype = wt.BOOL


def get_current_desktop_name() -> str:
    """Return the name of the Windows desktop assigned to the current thread (e.g. 'Default' or 'WinGuiAgent_...')."""
    hdesk = u32.GetThreadDesktop(k32.GetCurrentThreadId())
    if not hdesk:
        return ""
    needed = wt.DWORD(0)
    buf = ctypes.create_unicode_buffer(256)
    ok = u32.GetUserObjectInformationW(hdesk, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed))
    return buf.value if ok else ""


def _build_unicode_env_block(env: dict[str, str]) -> ctypes.Array:
    """Build null-terminated UTF-16LE environment block required by CreateProcessW(CREATE_UNICODE_ENVIRONMENT)."""
    items = sorted(env.items(), key=lambda kv: kv[0].upper())
    raw = "\x00".join(f"{k}={v}" for k, v in items) + "\x00\x00"
    return ctypes.create_unicode_buffer(raw)


class IsolatedDesktop:
    """Manages a dedicated Win32 desktop (`WinSta0\\WinGuiAgent_<id>`) so apps never touch the user's screen."""

    def __init__(self, name: str | None = None) -> None:
        self.name = name or f"WinGuiAgent_{uuid.uuid4().hex[:8]}"
        self.full_name = f"WinSta0\\{self.name}"
        self.hdesk: int | None = None
        self._prev_hdesk: int | None = None

    def create(self) -> dict[str, Any]:
        h = u32.CreateDesktopW(self.name, None, None, 0, GENERIC_ALL, None)
        if not h:
            err = ctypes.get_last_error()
            raise OSError(f"CreateDesktopW({self.name!r}) failed (WinError={err}).")
        self.hdesk = int(h)
        return {"name": self.name, "full_name": self.full_name, "handle": self.hdesk}

    def attach_current_thread(self) -> bool:
        """Bind calling thread to this isolated desktop (thread must not own windows on old desktop)."""
        if not self.hdesk:
            raise RuntimeError("IsolatedDesktop not created.")
        if self._prev_hdesk is None:
            self._prev_hdesk = int(u32.GetThreadDesktop(k32.GetCurrentThreadId()) or 0)
        return bool(u32.SetThreadDesktop(self.hdesk))

    def detach_current_thread(self) -> bool:
        if self._prev_hdesk:
            ok = bool(u32.SetThreadDesktop(self._prev_hdesk))
            self._prev_hdesk = None
            return ok
        return True

    def launch_process(
        self,
        cmd: list[str],
        cwd: str | None = None,
        env: dict[str, str] | None = None,
    ) -> int:
        """Spawn a Windows executable directly inside this isolated desktop via CreateProcessW."""
        if not self.hdesk:
            raise RuntimeError("IsolatedDesktop not created.")
        cmdline_str = subprocess.list2cmdline(cmd)
        cmdline_buf = ctypes.create_unicode_buffer(cmdline_str)
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(STARTUPINFOW)
        si.lpDesktop = self.full_name
        pi = PROCESS_INFORMATION()

        env_block = _build_unicode_env_block(env if env is not None else dict(os.environ))
        ok = k32.CreateProcessW(
            None,
            cmdline_buf,
            None,
            None,
            False,
            CREATE_UNICODE_ENVIRONMENT,
            ctypes.byref(env_block),
            cwd,
            ctypes.byref(si),
            ctypes.byref(pi),
        )
        if not ok:
            err = ctypes.get_last_error()
            raise OSError(f"CreateProcessW failed in desktop {self.full_name!r} (WinError={err}).")
        pid = int(pi.dwProcessId)
        k32.CloseHandle(pi.hThread)
        k32.CloseHandle(pi.hProcess)
        return pid

    def close(self) -> bool:
        self.detach_current_thread()
        if self.hdesk:
            ok = bool(u32.CloseDesktop(self.hdesk))
            self.hdesk = None
            return ok
        return True
