# -*- coding: utf-8 -*-
"""Live end-to-end visual tests against a deterministic native Win32 GUI fixture app (v0.3.0 full pipeline)."""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

from win_gui_agent.daemon import GuiSessionController
from win_gui_agent.runner import run_scenario
from win_gui_agent.win32_backend import is_pid_alive, terminate_process_tree

# Self-contained native Win32 GUI app: EDIT + BUTTON + CHECKBOX + COMBOBOX + STATIC + HMENU
_NATIVE_WIN32_FIXTURE = r"""
import ctypes
import ctypes.wintypes as wt
import sys

u32 = ctypes.windll.user32
g32 = ctypes.windll.gdi32
k32 = ctypes.windll.kernel32

WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_VISIBLE = 0x10000000
WS_CHILD = 0x40000000
WS_BORDER = 0x00800000
WS_TABSTOP = 0x00010000
ES_AUTOHSCROLL = 0x0080
BS_PUSHBUTTON = 0x00000000
BS_AUTOCHECKBOX = 0x00000003
CBS_DROPDOWNLIST = 0x0003
CB_ADDSTRING = 0x0143
CB_SETCURSEL = 0x014E
CB_GETCURSEL = 0x0147
CB_GETLBTEXT = 0x0148
BM_GETCHECK = 0x00F0
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_SETFONT = 0x0030
MF_STRING = 0x0000
MF_POPUP = 0x0010

ID_EDIT = 101
ID_BTN_CONFIRM = 102
ID_STATIC_STATUS = 103
ID_CHK_TERMS = 104
ID_COMBO_STATUS = 105
ID_MENU_CLEAR = 201

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HICON),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]

u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
u32.DefWindowProcW.restype = ctypes.c_ssize_t
u32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
]
u32.CreateWindowExW.restype = wt.HWND
u32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
u32.RegisterClassW.restype = wt.ATOM
u32.CreateMenu.restype = wt.HMENU
u32.CreatePopupMenu.restype = wt.HMENU
u32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
u32.SetWindowTextW.argtypes = [wt.HWND, wt.LPCWSTR]
u32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
u32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
u32.SendMessageW.restype = ctypes.c_ssize_t
k32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
k32.GetModuleHandleW.restype = wt.HINSTANCE
g32.CreateFontW.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.LPCWSTR,
]
g32.CreateFontW.restype = wt.HFONT

title = sys.argv[1] if len(sys.argv) > 1 else "WinGuiAgent Native Fixture"
hinst = k32.GetModuleHandleW(None)
handles = {}

def wndproc(hwnd, msg, wparam, lparam):
    if msg == WM_COMMAND:
        cmd_id = wparam & 0xFFFF
        if cmd_id == ID_BTN_CONFIRM:
            buf = ctypes.create_unicode_buffer(256)
            u32.GetWindowTextW(handles["edit"], buf, 256)
            chk = "SIM" if u32.SendMessageW(handles["chk"], BM_GETCHECK, 0, 0) == 1 else "NAO"
            sel = u32.SendMessageW(handles["combo"], CB_GETCURSEL, 0, 0)
            cbuf = ctypes.create_unicode_buffer(128)
            if sel >= 0:
                u32.SendMessageW(handles["combo"], CB_GETLBTEXT, sel, ctypes.addressof(cbuf))
            u32.SetWindowTextW(handles["status"], f"Confirmado: {buf.value} | {cbuf.value} | {chk}")
            return 0
        if cmd_id == ID_MENU_CLEAR:
            u32.SetWindowTextW(handles["edit"], "")
            u32.SetWindowTextW(handles["status"], "Limpo via menu")
            return 0
    elif msg == WM_DESTROY:
        u32.PostQuitMessage(0)
        return 0
    return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

cb = WNDPROC(wndproc)
cls_name = "WinGuiAgentFixtureWnd"
wc = WNDCLASSW()
wc.lpfnWndProc = cb
wc.hInstance = hinst
wc.hbrBackground = wt.HBRUSH(6)
wc.lpszClassName = cls_name
u32.RegisterClassW(ctypes.byref(wc))

menubar = u32.CreateMenu()
file_menu = u32.CreatePopupMenu()
u32.AppendMenuW(file_menu, MF_STRING, ID_MENU_CLEAR, "&Limpar")
u32.AppendMenuW(menubar, MF_POPUP, file_menu, "&Arquivo")

hwnd = u32.CreateWindowExW(
    0, cls_name, title, WS_OVERLAPPEDWINDOW | WS_VISIBLE,
    120, 120, 540, 390, None, menubar, hinst, None,
)
font = g32.CreateFontW(-19, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")

lbl_title = u32.CreateWindowExW(0, "STATIC", "Painel Visual Nativo", WS_CHILD | WS_VISIBLE, 30, 16, 440, 28, hwnd, None, hinst, None)
handles["edit"] = u32.CreateWindowExW(0, "EDIT", "", WS_CHILD | WS_VISIBLE | WS_BORDER | WS_TABSTOP | ES_AUTOHSCROLL, 30, 56, 440, 32, hwnd, wt.HMENU(ID_EDIT), hinst, None)
handles["combo"] = u32.CreateWindowExW(0, "COMBOBOX", "", WS_CHILD | WS_VISIBLE | WS_TABSTOP | CBS_DROPDOWNLIST, 30, 102, 220, 120, hwnd, wt.HMENU(ID_COMBO_STATUS), hinst, None)
handles["chk"] = u32.CreateWindowExW(0, "BUTTON", "Aceitar termos", WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_AUTOCHECKBOX, 270, 104, 200, 28, hwnd, wt.HMENU(ID_CHK_TERMS), hinst, None)
handles["btn"] = u32.CreateWindowExW(0, "BUTTON", "Confirmar", WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON, 30, 152, 160, 38, hwnd, wt.HMENU(ID_BTN_CONFIRM), hinst, None)
handles["status"] = u32.CreateWindowExW(0, "STATIC", "Aguardando entrada...", WS_CHILD | WS_VISIBLE, 30, 208, 460, 34, hwnd, wt.HMENU(ID_STATIC_STATUS), hinst, None)

for h in (lbl_title, handles["edit"], handles["combo"], handles["chk"], handles["btn"], handles["status"]):
    u32.SendMessageW(h, WM_SETFONT, font, 1)

for opt in ("Pendente", "Ativo", "Cancelado"):
    b = ctypes.create_unicode_buffer(opt)
    u32.SendMessageW(handles["combo"], CB_ADDSTRING, 0, ctypes.addressof(b))
u32.SendMessageW(handles["combo"], CB_SETCURSEL, 0, 0)

msg = wt.MSG()
while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
    u32.TranslateMessage(ctypes.byref(msg))
    u32.DispatchMessageW(ctypes.byref(msg))
"""


class LiveEndToEndVisualTests(unittest.TestCase):
    def test_generic_gui_scenario_end_to_end(self) -> None:
        """Exercises start -> wait stable -> SoM+OCR inspect -> layout lint -> type -> select -> checkbox -> self-healing OCR click -> crop zoom -> perceptual SSIM diff -> menu -> resize -> export -> no_crash -> replay."""
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            app_script = root / "native_gui.py"
            app_script.write_text(_NATIVE_WIN32_FIXTURE, encoding="utf-8")
            out_dir = root / "run_out"
            baseline_png = root / "baseline.png"
            exported_json = root / "exported_scenario.json"

            scenario = {
                "name": "win32_e2e_v03_full",
                "steps": [
                    {
                        "label": "Iniciar app GUI generico sem banco",
                        "action": "start",
                        "exe_path": sys.executable,
                        "args": [str(app_script), "WinGuiAgent Demo Fixture"],
                        "wait_s": 0.8,
                    },
                    {
                        "label": "Aguardar janela da fixture",
                        "action": "wait",
                        "cls": "WinGuiAgentFixtureWnd",
                        "timeout_s": 10,
                    },
                    {
                        "label": "Aguardar estabilidade visual",
                        "action": "wait",
                        "cls": "WinGuiAgentFixtureWnd",
                        "stable": True,
                        "stable_duration_s": 0.35,
                        "timeout_s": 8,
                    },
                    {
                        "label": "Inspecionar com Set-of-Mark, grade e OCR enrich",
                        "action": "inspect",
                        "cls": "WinGuiAgentFixtureWnd",
                        "annotate": True,
                        "grid": True,
                        "ocr_enrich": True,
                        "delta": True,
                    },
                    {
                        "label": "Auditar layout visual automaticamente (sem baseline)",
                        "action": "assert",
                        "kind": "layout_clean",
                        "cls": "WinGuiAgentFixtureWnd",
                    },
                    {
                        "label": "Digitar texto no campo Edit via control_type",
                        "action": "type",
                        "cls": "WinGuiAgentFixtureWnd",
                        "control_type": "Edit",
                        "text": "Teste 2026",
                        "mode": "char",
                    },
                    {
                        "label": "Selecionar opcao Ativo na ComboBox",
                        "action": "select",
                        "cls": "WinGuiAgentFixtureWnd",
                        "control_type": "ComboBox",
                        "option": "Ativo",
                    },
                    {
                        "label": "Marcar checkbox Aceitar termos (idempotente)",
                        "action": "checkbox",
                        "cls": "WinGuiAgentFixtureWnd",
                        "name": "Aceitar termos",
                        "checked": True,
                    },
                    {
                        "label": "Clicar no botao Confirmar via OCR visual nativo",
                        "action": "click",
                        "cls": "WinGuiAgentFixtureWnd",
                        "ocr_text": "Confirmar",
                    },
                    {
                        "label": "Validar resposta completa (Edit + ComboBox + CheckBox)",
                        "action": "assert",
                        "kind": "text_visible",
                        "cls": "WinGuiAgentFixtureWnd",
                        "text": "Confirmado: Teste 2026 | Ativo | SIM",
                    },
                    {
                        "label": "Zoom/Crop na area de status com OCR",
                        "action": "crop",
                        "cls": "WinGuiAgentFixtureWnd",
                        "rect": [20, 230, 500, 310],
                        "zoom": 1.5,
                        "run_ocr": True,
                    },
                    {
                        "label": "Criar baseline visual",
                        "action": "assert",
                        "kind": "visual_match",
                        "cls": "WinGuiAgentFixtureWnd",
                        "baseline": str(baseline_png),
                        "update_baseline": True,
                    },
                    {
                        "label": "Comparar baseline com SSIM, anti-shift e auto-mask",
                        "action": "assert",
                        "kind": "visual_match",
                        "cls": "WinGuiAgentFixtureWnd",
                        "baseline": str(baseline_png),
                        "max_diff_ratio": 0.02,
                        "max_shift_px": 1,
                        "min_ssim": 0.96,
                        "auto_mask_dynamic": True,
                    },
                    {
                        "label": "Acionar menu Arquivo > Limpar",
                        "action": "menu",
                        "cls": "WinGuiAgentFixtureWnd",
                        "menu_action": "invoke",
                        "path": "Arquivo > Limpar",
                    },
                    {
                        "label": "Confirmar efeito do menu na tela",
                        "action": "assert",
                        "kind": "text_visible",
                        "cls": "WinGuiAgentFixtureWnd",
                        "text": "Limpo via menu",
                    },
                    {
                        "label": "Redimensionar janela",
                        "action": "window",
                        "cls": "WinGuiAgentFixtureWnd",
                        "window_action": "resize",
                        "w": 600,
                        "h": 420,
                    },
                    {
                        "label": "Exportar passos gravados para JSON",
                        "action": "export_scenario",
                        "name": "exported_e2e",
                        "out_path": str(exported_json),
                    },
                    {
                        "label": "Garantir ausencia de crash",
                        "action": "assert",
                        "kind": "no_crash",
                    },
                ],
            }

            report = run_scenario(scenario, out_dir=out_dir)
            self.assertTrue(report["passed"], msg=f"E2E scenario failed: {report}")
            self.assertEqual(report["executed_steps"], len(scenario["steps"]))
            self.assertTrue(pathlib.Path(report["report_json"]).is_file())
            self.assertTrue(pathlib.Path(report["replay_html"]).is_file())
            self.assertTrue(baseline_png.is_file())
            self.assertTrue(exported_json.is_file())

    def test_attach_and_detach_preserves_external_process(self) -> None:
        """Attaching to a running app and stopping must detach WITHOUT killing the user's app."""
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            app_script = root / "native_attach.py"
            app_script.write_text(_NATIVE_WIN32_FIXTURE, encoding="utf-8")

            proc = subprocess.Popen([sys.executable, str(app_script), "WinGuiAgent Attach Test"])
            try:
                time.sleep(0.8)
                ctrl = GuiSessionController(out_dir=root / "shots")
                att = ctrl.attach({"title": "WinGuiAgent Attach Test", "annotate": True})
                self.assertTrue(att["attached"])
                self.assertEqual(att["pid"], proc.pid)
                self.assertGreaterEqual(att["window_count"], 1)

                stop_res = ctrl.stop()
                self.assertTrue(stop_res["detached"])
                self.assertEqual(stop_res["killed_pids"], [])
                self.assertTrue(is_pid_alive(proc.pid))
            finally:
                terminate_process_tree([proc.pid])
                try:
                    proc.wait(timeout=3)
                except Exception:  # noqa: BLE001
                    pass


if __name__ == "__main__":
    unittest.main()
