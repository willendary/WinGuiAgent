# -*- coding: utf-8 -*-
"""Process diagnostics: UAC/UIPI elevation detection and RAM / CPU / GDI / USER handle / latency tracking."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import time
from typing import Any, Iterable

k32 = ctypes.windll.kernel32
u32 = ctypes.windll.user32
adv = ctypes.windll.advapi32
psapi = ctypes.windll.psapi

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20
GR_GDIOBJECTS = 0
GR_USEROBJECTS = 1
ERROR_ACCESS_DENIED = 5


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("PageFaultCount", wt.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wt.DWORD), ("dwHighDateTime", wt.DWORD)]


k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.OpenProcess.restype = wt.HANDLE
k32.GetCurrentProcess.argtypes = []
k32.GetCurrentProcess.restype = wt.HANDLE
k32.CloseHandle.argtypes = [wt.HANDLE]
k32.CloseHandle.restype = wt.BOOL
k32.GetProcessHandleCount.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
k32.GetProcessHandleCount.restype = wt.BOOL
k32.GetProcessTimes.argtypes = [
    wt.HANDLE,
    ctypes.POINTER(FILETIME),
    ctypes.POINTER(FILETIME),
    ctypes.POINTER(FILETIME),
    ctypes.POINTER(FILETIME),
]
k32.GetProcessTimes.restype = wt.BOOL

u32.GetGuiResources.argtypes = [wt.HANDLE, wt.DWORD]
u32.GetGuiResources.restype = wt.DWORD

adv.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
adv.OpenProcessToken.restype = wt.BOOL
adv.GetTokenInformation.argtypes = [
    wt.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wt.DWORD,
    ctypes.POINTER(wt.DWORD),
]
adv.GetTokenInformation.restype = wt.BOOL

psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX), wt.DWORD]
psapi.GetProcessMemoryInfo.restype = wt.BOOL


def _filetime_to_seconds(ft: FILETIME) -> float:
    raw = (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)
    return raw / 10_000_000.0


def is_process_elevated(pid: int | None = None) -> tuple[bool | None, int]:
    """Return (is_elevated, last_error). Uses TokenElevation via advapi32."""
    own = pid is None or int(pid) == os.getpid()
    hproc = k32.GetCurrentProcess() if own else k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not hproc:
        return None, ctypes.get_last_error()
    htok = wt.HANDLE()
    try:
        if not adv.OpenProcessToken(hproc, TOKEN_QUERY, ctypes.byref(htok)):
            return None, ctypes.get_last_error()
        try:
            elev = wt.DWORD(0)
            ret_len = wt.DWORD(0)
            ok = adv.GetTokenInformation(
                htok, TOKEN_ELEVATION, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(ret_len)
            )
            if not ok:
                return None, ctypes.get_last_error()
            return bool(elev.value), 0
        finally:
            k32.CloseHandle(htok)
    finally:
        if not own:
            k32.CloseHandle(hproc)


def check_uipi_mismatch(target_pid: int) -> dict[str, Any]:
    """Detect whether target_pid is elevated (Admin) while WinGuiAgent is non-elevated (UIPI message block)."""
    self_elev, _ = is_process_elevated(None)
    tgt_elev, err = is_process_elevated(target_pid)

    # Opening an elevated process token from a non-elevated process returns ERROR_ACCESS_DENIED (5)
    inferred_elevated = (tgt_elev is True) or (tgt_elev is None and err == ERROR_ACCESS_DENIED and self_elev is False)
    uipi_blocked = bool(inferred_elevated and self_elev is False)
    warning = None
    if uipi_blocked:
        warning = (
            f"UAC/UIPI bloqueio detectado: PID={target_pid} esta rodando elevado (Administrador), "
            "mas o WinGuiAgent nao esta elevado. Cliques/teclas/mensagens Win32 podem ser bloqueados pelo Windows. "
            "Execute o WinGuiAgent/terminal como Administrador para controlar este processo."
        )
    return {
        "self_elevated": bool(self_elev),
        "target_elevated": True if inferred_elevated else tgt_elev,
        "uipi_blocked": uipi_blocked,
        "warning": warning,
    }


def sample_process_metrics(pids: Iterable[int]) -> dict[str, Any]:
    """Sample combined RAM, Private bytes, GDI handles, USER handles, kernel handles, and CPU time across PIDs."""
    total_ws = 0
    total_peak_ws = 0
    total_priv = 0
    total_gdi = 0
    total_user = 0
    total_handles = 0
    total_cpu = 0.0
    sampled = 0

    for pid in sorted({int(p) for p in pids if p and int(p) > 0}):
        h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
        if not h:
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            continue
        try:
            sampled += 1
            pmc = PROCESS_MEMORY_COUNTERS_EX()
            pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS_EX)
            if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                total_ws += int(pmc.WorkingSetSize)
                total_peak_ws += int(pmc.PeakWorkingSetSize)
                total_priv += int(pmc.PrivateUsage)
            total_gdi += int(u32.GetGuiResources(h, GR_GDIOBJECTS))
            total_user += int(u32.GetGuiResources(h, GR_USEROBJECTS))
            hc = wt.DWORD(0)
            if k32.GetProcessHandleCount(h, ctypes.byref(hc)):
                total_handles += int(hc.value)
            ft_create, ft_exit, ft_kernel, ft_user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
            if k32.GetProcessTimes(
                h, ctypes.byref(ft_create), ctypes.byref(ft_exit), ctypes.byref(ft_kernel), ctypes.byref(ft_user)
            ):
                total_cpu += _filetime_to_seconds(ft_kernel) + _filetime_to_seconds(ft_user)
        finally:
            k32.CloseHandle(h)

    mb = 1024.0 * 1024.0
    return {
        "ts": round(time.time(), 3),
        "process_count": sampled,
        "working_set_mb": round(total_ws / mb, 2),
        "peak_working_set_mb": round(total_peak_ws / mb, 2),
        "private_mb": round(total_priv / mb, 2),
        "gdi_handles": total_gdi,
        "user_handles": total_user,
        "kernel_handles": total_handles,
        "cpu_time_s": round(total_cpu, 3),
    }


class PerfTracker:
    """Tracks per-step resource consumption & response latency and flags potential RAM / GDI / USER handle leaks."""

    def __init__(self, gdi_leak_warn: int = 150, user_leak_warn: int = 150, ram_leak_warn_mb: float = 150.0) -> None:
        self.samples: list[dict[str, Any]] = []
        self.gdi_leak_warn = int(gdi_leak_warn)
        self.user_leak_warn = int(user_leak_warn)
        self.ram_leak_warn_mb = float(ram_leak_warn_mb)

    def reset(self) -> None:
        self.samples.clear()

    def record(self, action: str, pids: Iterable[int], latency_ms: float | None = None) -> dict[str, Any]:
        m = sample_process_metrics(pids)
        entry = {
            "step": len(self.samples) + 1,
            "action": action,
            "latency_ms": round(float(latency_ms), 1) if latency_ms is not None else None,
            **m,
        }
        self.samples.append(entry)
        if len(self.samples) > 400:
            self.samples = self.samples[-400:]
        return entry

    def summary(self) -> dict[str, Any]:
        if not self.samples:
            return {"sample_count": 0, "leak_warnings": []}
        base = self.samples[0]
        latest = self.samples[-1]
        ram_growth = round(latest["working_set_mb"] - base["working_set_mb"], 2)
        gdi_growth = int(latest["gdi_handles"] - base["gdi_handles"])
        user_growth = int(latest["user_handles"] - base["user_handles"])
        lats = [float(s["latency_ms"]) for s in self.samples if s.get("latency_ms") is not None]

        warnings: list[str] = []
        if gdi_growth >= self.gdi_leak_warn:
            warnings.append(f"Possivel GDI handle leak: +{gdi_growth} handles ({base['gdi_handles']} -> {latest['gdi_handles']}).")
        if user_growth >= self.user_leak_warn:
            warnings.append(f"Possivel USER handle leak: +{user_growth} handles ({base['user_handles']} -> {latest['user_handles']}).")
        if ram_growth >= self.ram_leak_warn_mb:
            warnings.append(f"Crescimento acentuado de RAM: +{ram_growth} MB ({base['working_set_mb']} -> {latest['working_set_mb']} MB).")

        return {
            "sample_count": len(self.samples),
            "baseline": base,
            "latest": latest,
            "peak_ram_mb": max(s["working_set_mb"] for s in self.samples),
            "peak_gdi_handles": max(s["gdi_handles"] for s in self.samples),
            "peak_user_handles": max(s["user_handles"] for s in self.samples),
            "ram_growth_mb": ram_growth,
            "gdi_growth": gdi_growth,
            "user_growth": user_growth,
            "avg_latency_ms": round(sum(lats) / len(lats), 1) if lats else None,
            "max_latency_ms": round(max(lats), 1) if lats else None,
            "leak_warnings": warnings,
        }

    def evaluate_budget(self, budget: dict[str, Any], current_pids: Iterable[int] | None = None) -> dict[str, Any]:
        if current_pids is not None:
            self.record("perf_budget", current_pids)
        s = self.summary()
        if s["sample_count"] == 0:
            return {"passed": False, "violations": ["Nenhuma metrica coletada."], "summary": s}
        latest = s["latest"]
        violations: list[str] = []
        if budget.get("max_ram_mb") is not None and latest["working_set_mb"] > float(budget["max_ram_mb"]):
            violations.append(f"RAM {latest['working_set_mb']} MB > limite {budget['max_ram_mb']} MB.")
        if budget.get("max_gdi_handles") is not None and latest["gdi_handles"] > int(budget["max_gdi_handles"]):
            violations.append(f"GDI handles {latest['gdi_handles']} > limite {budget['max_gdi_handles']}.")
        if budget.get("max_user_handles") is not None and latest["user_handles"] > int(budget["max_user_handles"]):
            violations.append(f"USER handles {latest['user_handles']} > limite {budget['max_user_handles']}.")
        if budget.get("max_ram_growth_mb") is not None and s["ram_growth_mb"] > float(budget["max_ram_growth_mb"]):
            violations.append(f"Crescimento RAM +{s['ram_growth_mb']} MB > limite +{budget['max_ram_growth_mb']} MB.")
        if budget.get("max_gdi_growth") is not None and s["gdi_growth"] > int(budget["max_gdi_growth"]):
            violations.append(f"Crescimento GDI +{s['gdi_growth']} > limite +{budget['max_gdi_growth']}.")
        if budget.get("max_latency_ms") is not None and s["max_latency_ms"] is not None and s["max_latency_ms"] > float(budget["max_latency_ms"]):
            violations.append(f"Latencia maxima {s['max_latency_ms']} ms > limite {budget['max_latency_ms']} ms.")
        return {"passed": not violations, "violations": violations, "summary": s}
