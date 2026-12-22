# -*- coding: utf-8 -*-
"""GUI backend adapters decoupling autonomous engines from OS-specific APIs while preserving Windows STA."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import hashlib
import html
import pathlib
import tempfile
import threading
import time
from typing import Any

from win_gui_agent.core.contracts import UIElement, UIStateSnapshot
from win_gui_agent.errors import (
    CrashDetectedError,
    ElementNotFoundError,
    InvalidArgumentError,
    WindowNotFoundError,
)


class GuiBackendAdapter(ABC):
    """Abstract adapter between WinGuiAgent v2.0 engines and either Windows STA sessions or test sandboxes."""

    backend_name: str = "abstract"

    @abstractmethod
    def list_windows(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def list_sessions(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def capture_snapshot(self, session_id: str | None = None, *, include_ocr: bool = True) -> UIStateSnapshot:
        raise NotImplementedError

    @abstractmethod
    def execute_action(
        self,
        action_type: str,
        params: dict[str, Any],
        *,
        session_id: str | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def render_preview_svg(self, session_id: str | None = None) -> str:
        snap = self.capture_snapshot(session_id, include_ocr=False)
        return render_snapshot_svg(snap)


def render_snapshot_svg(snapshot: UIStateSnapshot, *, width: int = 960, height: int = 580) -> str:
    """Render an XSS-escaped SVG representation of a UIStateSnapshot with bounding boxes and labels."""
    title = html.escape(snapshot.window_title or "Desktop")
    app = html.escape(snapshot.app_name or "Windows")
    status_color = "#10B981" if snapshot.is_responding else "#EF4444"
    status_label = "Responsiva" if snapshot.is_responding else "Nao responsiva"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="100%" height="100%" role="img" aria-label="Preview da janela {title}">',
        '<rect x="0" y="0" width="960" height="580" fill="#0B1220"/>',
        '<rect x="20" y="18" width="920" height="544" rx="8" fill="#111C2E" stroke="#334155" stroke-width="1.5"/>',
        '<rect x="20" y="18" width="920" height="36" rx="8" fill="#1E293B"/>',
        f'<circle cx="42" cy="36" r="5" fill="{status_color}"/>',
        f'<text x="56" y="40" fill="#F8FAFC" font-family="system-ui, sans-serif" font-size="13" font-weight="600">{title}</text>',
        f'<text x="920" y="40" text-anchor="end" fill="#94A3B8" font-family="monospace" font-size="11">{app} · {status_label}</text>',
    ]
    palette = {
        "Button": ("#1E3A5F", "#38BDF8"),
        "Edit": ("#172538", "#A78BFA"),
        "MenuItem": ("#1E293B", "#94A3B8"),
        "Dialog": ("#2E1A1E", "#F87171"),
        "Table": ("#162A2C", "#34D399"),
        "Text": ("#162032", "#CBD5E1"),
    }
    for el in snapshot.elements[:45]:
        r = el.rect if len(el.rect) == 4 else el.rel_rect
        if len(r) != 4:
            continue
        x1, y1, x2, y2 = r
        if x2 <= x1 or y2 <= y1:
            continue
        sx1 = max(28, min(width - 40, int(x1)))
        sy1 = max(62, min(height - 32, int(y1)))
        sw = max(24, min(width - 28 - sx1, int(x2 - x1)))
        sh = max(20, min(height - 24 - sy1, int(y2 - y1)))
        fill, stroke = palette.get(el.control_type, ("#172133", "#64748B"))
        if not el.enabled:
            stroke = "#475569"
        label = html.escape((el.name or el.control_type)[:38])
        val = html.escape(("***" if el.is_password else (el.value or el.text))[:48])
        parts.append(
            f'<g data-element-id="{html.escape(el.element_id)}">'
            f'<rect x="{sx1}" y="{sy1}" width="{sw}" height="{sh}" rx="4" fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>'
            f'<text x="{sx1 + 8}" y="{sy1 + 16}" fill="#E2E8F0" font-family="system-ui, sans-serif" font-size="11" font-weight="500">{label}</text>'
        )
        if val and sh >= 36:
            parts.append(
                f'<text x="{sx1 + 8}" y="{sy1 + 33}" fill="#94A3B8" font-family="monospace" font-size="10">{val}</text>'
            )
        parts.append("</g>")
    if snapshot.dialogs:
        dlg = html.escape(str(snapshot.dialogs[0].get("title") or "")[:60])
        parts.append('<rect x="250" y="190" width="460" height="150" rx="8" fill="#1E293B" stroke="#F59E0B" stroke-width="2"/>')
        parts.append(f'<text x="272" y="222" fill="#FDE68A" font-family="system-ui, sans-serif" font-size="13" font-weight="600">Dialogo ativo: {dlg}</text>')
    parts.append("</svg>")
    return "".join(parts)


class WindowsSessionAdapter(GuiBackendAdapter):
    """Production Windows adapter wrapping the existing v1.0 GuiSessionController (STA-safe)."""

    backend_name = "windows_sta"

    def __init__(self, controller: Any) -> None:
        self._controller = controller

    def list_windows(self) -> list[dict[str, Any]]:
        if hasattr(self._controller, "list_windows"):
            return list(self._controller.list_windows())
        return []

    def list_sessions(self) -> list[dict[str, Any]]:
        if hasattr(self._controller, "list_sessions"):
            return list(self._controller.list_sessions())
        return []

    def capture_snapshot(self, session_id: str | None = None, *, include_ocr: bool = True) -> UIStateSnapshot:
        sid = session_id or self._pick_default_session()
        if not sid:
            wins = self.list_windows()
            return UIStateSnapshot(
                session_id="",
                app_name="Windows Desktop",
                window_title=wins[0].get("title", "") if wins else "",
                window_cls=wins[0].get("class_name", "") if wins else "",
                windows=wins,
                sources_used=["win32"],
                metadata={"backend": self.backend_name},
            )
        inspected = self._controller.inspect(sid, max_depth=8, max_elements=150)
        raw_els = inspected.get("elements") or []
        elements: list[UIElement] = []
        for idx, item in enumerate(raw_els):
            rect_raw = item.get("rel_rect") or item.get("rect") or [0, 0, 0, 0]
            rect = [int(rect_raw[i]) if i < len(rect_raw) else 0 for i in range(4)]
            elements.append(
                UIElement(
                    element_id=str(item.get("id") or f"el_{idx}"),
                    ref=idx + 1,
                    name=str(item.get("name") or ""),
                    text=str(item.get("text") or item.get("name") or ""),
                    control_type=str(item.get("control_type") or item.get("class_name") or "Control"),
                    cls=str(item.get("class_name") or ""),
                    automation_id=str(item.get("automation_id") or ""),
                    source="uia",
                    enabled=bool(item.get("enabled", True)),
                    visible=bool(item.get("visible", True)),
                    is_password=bool(item.get("is_password", False)),
                    value=str(item.get("value") or ""),
                    rect=rect,
                    rel_rect=rect,
                    confidence=0.95,
                )
            )
        ocr_text = ""
        sources = ["uia", "win32"]
        if include_ocr and hasattr(self._controller, "ocr"):
            try:
                ocr_res = self._controller.ocr(sid)
                ocr_text = str(ocr_res.get("text") or "")
                sources.append("ocr")
            except Exception:
                ocr_text = ""
        win = inspected.get("window") or {}
        h_src = f"{win.get('title','')}|{len(elements)}|{ocr_text[:200]}".encode("utf-8", errors="ignore")
        return UIStateSnapshot(
            session_id=sid,
            app_name=str(win.get("process_name") or win.get("class_name") or ""),
            process_name=str(win.get("process_name") or ""),
            window_title=str(win.get("title") or ""),
            window_cls=str(win.get("class_name") or ""),
            is_responding=not bool(win.get("hung", False)),
            elements=elements,
            windows=self.list_windows(),
            ocr_text=ocr_text,
            state_hash=hashlib.sha256(h_src).hexdigest()[:16],
            sources_used=sources,
            metadata={"backend": self.backend_name, "window": win},
        )

    def _pick_default_session(self) -> str:
        sessions = self.list_sessions()
        if sessions:
            return str(sessions[0].get("session_id") or "")
        return ""

    def execute_action(
        self,
        action_type: str,
        params: dict[str, Any],
        *,
        session_id: str | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        act = action_type.strip().lower()
        sid = session_id or params.get("session_id") or self._pick_default_session()
        if act in ("open_app", "start", "launch"):
            return self._controller.start(
                exe_path=str(params.get("exe_path") or params.get("app") or ""),
                args=list(params.get("args") or []),
                wait_s=float(params.get("wait_s", min(timeout_s, 10.0))),
            )
        if not sid:
            raise WindowNotFoundError("Nenhuma sessao Windows ativa disponivel para executar a acao.")
        if act in ("click", "double_click", "right_click"):
            return self._controller.click(
                sid,
                name=params.get("name") or params.get("target"),
                automation_id=params.get("automation_id"),
                control_type=params.get("control_type"),
                ocr_text=params.get("ocr_text"),
                x=params.get("x"),
                y=params.get("y"),
                double=(act == "double_click"),
                button="right" if act == "right_click" else "left",
            )
        if act in ("type", "type_text", "set_value"):
            return self._controller.type_text(
                sid,
                text=str(params.get("text") or params.get("value") or ""),
                name=params.get("name") or params.get("target"),
                automation_id=params.get("automation_id"),
                clear_first=bool(params.get("clear_first", False)),
            )
        if act in ("key", "keys", "hotkey", "shortcut"):
            return self._controller.send_keys(sid, keys=str(params.get("keys") or params.get("shortcut") or ""))
        if act == "menu":
            return self._controller.click_menu(sid, path=str(params.get("path") or ""))
        if act in ("focus", "activate", "window_focus"):
            return self._controller.focus(sid)
        if act in ("wait", "wait_for"):
            return self._controller.wait_for(
                sid,
                condition=str(params.get("condition") or "responsive"),
                timeout_s=float(params.get("timeout_s", timeout_s)),
            )
        if act == "stop":
            return self._controller.stop(sid, kill_attached=bool(params.get("kill_attached", False)))
        raise InvalidArgumentError(f"Acao '{action_type}' nao suportada no WindowsSessionAdapter.")


def _mk_el(
    eid: str,
    name: str,
    ctype: str,
    aid: str,
    cls: str,
    value: str,
    rect: list[int],
) -> UIElement:
    return UIElement(
        element_id=eid,
        name=name,
        text=name,
        control_type=ctype,
        cls=cls,
        automation_id=aid,
        value=value,
        rect=list(rect),
        rel_rect=list(rect),
        source="uia",
        confidence=0.95,
    )


@dataclass
class _VirtualWindow:
    session_id: str
    app_name: str
    window_title: str
    window_cls: str
    elements: list[UIElement] = field(default_factory=list)
    responsive: bool = True
    crashed: bool = False
    focused: bool = True
    active_dialog: str | None = None
    dialog_elements: list[UIElement] = field(default_factory=list)
    document_text: str = ""
    saved_files: list[str] = field(default_factory=list)
    last_action: str = ""
    version: int = 1


class VirtualDesktopAdapter(GuiBackendAdapter):
    """Deterministic cross-platform sandbox desktop for real end-to-end testing and Studio demos.

    Explicitly reports `backend="virtual_sandbox"`. Supports real file writes inside `workspace_root`,
    multi-window focus, dialogs, element renaming, hung-window injection, and crash injection.
    """

    backend_name = "virtual_sandbox"

    def __init__(self, *, workspace_root: str | pathlib.Path | None = None) -> None:
        self.workspace_root = pathlib.Path(
            workspace_root or (pathlib.Path(tempfile.gettempdir()) / "win_gui_agent_sandbox")
        ).resolve()
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._windows: dict[str, _VirtualWindow] = {}
        self._active_session_id: str | None = None
        self.spawn_app("erp_financeiro", title="ERP Financeiro — Lancamentos", focus=True)

    def spawn_app(self, app_name: str, *, title: str | None = None, focus: bool = True) -> str:
        key = (app_name or "notepad").strip().lower()
        with self._lock:
            sid = f"vsess_{len(self._windows) + 1}_{key[:12]}"
            if "notepad" in key or "bloco" in key:
                win = _VirtualWindow(
                    session_id=sid,
                    app_name="notepad.exe",
                    window_title=title or "Sem titulo - Bloco de Notas",
                    window_cls="Notepad",
                    elements=[
                        _mk_el("mb_file", "Arquivo", "MenuItem", "MenuFile", "Menu", "", [36, 66, 118, 92]),
                        _mk_el("mb_edit", "Editar", "MenuItem", "MenuEdit", "Menu", "", [124, 66, 206, 92]),
                        _mk_el("btn_save", "Salvar", "Button", "BtnSave", "Button", "", [220, 66, 310, 92]),
                        _mk_el("ed_main", "Editor de Texto", "Edit", "NotepadEditor", "RichEditD2DPT", "", [36, 106, 924, 520]),
                    ],
                )
            elif "calc" in key:
                win = _VirtualWindow(
                    session_id=sid,
                    app_name="calc.exe",
                    window_title=title or "Calculadora",
                    window_cls="ApplicationFrameWindow",
                    elements=[
                        _mk_el("calc_disp", "Resultado", "Text", "CalculatorResults", "TextBlock", "0", [40, 74, 420, 126]),
                        _mk_el("calc_7", "Sete", "Button", "num7Button", "Button", "", [40, 146, 120, 196]),
                        _mk_el("calc_plus", "Mais", "Button", "plusButton", "Button", "", [134, 146, 214, 196]),
                        _mk_el("calc_eq", "Igual", "Button", "equalButton", "Button", "", [228, 146, 308, 196]),
                    ],
                )
            else:
                win = _VirtualWindow(
                    session_id=sid,
                    app_name=f"{key}.exe" if not key.endswith(".exe") else key,
                    window_title=title or f"{app_name} - Aplicacao Windows",
                    window_cls="WinGuiAppWindow",
                    elements=[
                        _mk_el("nav_home", "Visao Geral", "Button", "NavHome", "Button", "", [36, 72, 180, 108]),
                        _mk_el("nav_rel", "Relatorios", "Button", "NavReports", "Button", "", [192, 72, 336, 108]),
                        _mk_el("btn_new", "Novo Lancamento", "Button", "BtnNewEntry", "Button", "", [350, 72, 510, 108]),
                        _mk_el("inp_search", "Campo de Busca", "Edit", "SearchInput", "Edit", "", [530, 72, 820, 108]),
                        _mk_el("btn_export", "Exportar CSV", "Button", "BtnExport", "Button", "", [832, 72, 924, 108]),
                        _mk_el("tbl_main", "Tabela de Lancamentos", "Table", "EntriesGrid", "DataGrid", "3 registros ativos", [36, 126, 924, 440]),
                        _mk_el("btn_delete", "Excluir Registro", "Button", "BtnDelete", "Button", "", [36, 460, 196, 498]),
                        _mk_el("btn_save_erp", "Salvar Alteracoes", "Button", "BtnSaveErp", "Button", "", [212, 460, 384, 498]),
                    ],
                )
            self._windows[sid] = win
            if focus:
                for other in self._windows.values():
                    other.focused = other.session_id == sid
                self._active_session_id = sid
            return sid

    def inject_failure_state(
        self,
        session_id: str | None = None,
        *,
        responsive: bool | None = None,
        crashed: bool | None = None,
        unexpected_dialog: str | None = None,
        rename_element: tuple[str, str] | None = None,
        lose_focus: bool = False,
        close_window: bool = False,
    ) -> None:
        with self._lock:
            sid = session_id or self._active_session_id
            if not sid or sid not in self._windows:
                raise WindowNotFoundError(f"Sessao virtual inexistente: {sid}")
            win = self._windows[sid]
            if close_window:
                del self._windows[sid]
                if self._active_session_id == sid:
                    self._active_session_id = next(iter(self._windows), None)
                return
            if responsive is not None:
                win.responsive = responsive
            if crashed is not None:
                win.crashed = crashed
            if unexpected_dialog is not None:
                win.active_dialog = unexpected_dialog or None
                if unexpected_dialog:
                    win.dialog_elements = [
                        _mk_el("dlg_ok", "OK", "Button", "DialogOk", "Button", "", [510, 286, 595, 320]),
                        _mk_el("dlg_cancel", "Cancelar", "Button", "DialogCancel", "Button", "", [605, 286, 695, 320]),
                    ]
                else:
                    win.dialog_elements = []
            if rename_element is not None:
                old_name, new_name = rename_element
                for el in win.elements:
                    if el.name.lower() == old_name.lower():
                        el.name = new_name
                        el.text = new_name
            if lose_focus:
                win.focused = False
            win.version += 1

    def list_windows(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "session_id": w.session_id,
                    "app_name": w.app_name,
                    "title": w.window_title,
                    "class_name": w.window_cls,
                    "focused": w.focused,
                    "responsive": w.responsive,
                    "crashed": w.crashed,
                    "active_dialog": w.active_dialog,
                    "backend": self.backend_name,
                }
                for w in self._windows.values()
            ]

    def list_sessions(self) -> list[dict[str, Any]]:
        return self.list_windows()

    def _resolve_window(self, session_id: str | None = None) -> _VirtualWindow:
        sid = session_id or self._active_session_id
        if sid and sid in self._windows:
            return self._windows[sid]
        if self._windows:
            return next(iter(self._windows.values()))
        raise WindowNotFoundError("Nenhuma janela aberta no ambiente sandbox.")

    def capture_snapshot(self, session_id: str | None = None, *, include_ocr: bool = True) -> UIStateSnapshot:
        with self._lock:
            if not self._windows:
                return UIStateSnapshot(
                    session_id="",
                    app_name="Desktop",
                    window_title="Area de Trabalho (sem janelas abertas)",
                    window_cls="Progman",
                    windows=[],
                    sources_used=["virtual_sandbox"],
                    metadata={"backend": self.backend_name},
                )
            win = self._resolve_window(session_id)
            all_els = [
                UIElement(
                    element_id=e.element_id,
                    ref=idx + 1,
                    name=e.name,
                    text=e.text,
                    control_type=e.control_type,
                    cls=e.cls,
                    automation_id=e.automation_id,
                    source=e.source,
                    enabled=e.enabled,
                    visible=e.visible,
                    is_password=e.is_password,
                    value=e.value,
                    rect=list(e.rect),
                    rel_rect=list(e.rel_rect),
                    confidence=e.confidence,
                )
                for idx, e in enumerate(win.elements + win.dialog_elements)
            ]
            ocr_lines = [win.window_title]
            if win.active_dialog:
                ocr_lines.append(f"Dialogo: {win.active_dialog}")
            for e in all_els:
                if e.name:
                    ocr_lines.append(e.name)
                if e.value and not e.is_password:
                    ocr_lines.append(e.value)
            ocr_text = "\n".join(ocr_lines) if include_ocr else ""
            h_src = f"{win.session_id}|{win.version}|{win.window_title}|{win.active_dialog}|{ocr_text}".encode("utf-8")
            dialogs = [{"title": win.active_dialog}] if win.active_dialog else []
            return UIStateSnapshot(
                session_id=win.session_id,
                app_name=win.app_name,
                process_name=win.app_name,
                window_title=win.window_title,
                window_cls=win.window_cls,
                is_focused=win.focused,
                is_responding=win.responsive and not win.crashed,
                elements=all_els,
                windows=self.list_windows(),
                ocr_text=ocr_text,
                dialogs=dialogs,
                state_hash=hashlib.sha256(h_src).hexdigest()[:16],
                sources_used=["uia", "ocr"] if include_ocr else ["uia"],
                metadata={
                    "backend": self.backend_name,
                    "focused": win.focused,
                    "crashed": win.crashed,
                    "saved_files": list(win.saved_files),
                },
            )

    def _find_element(self, win: _VirtualWindow, params: dict[str, Any]) -> UIElement | None:
        pool = win.dialog_elements + win.elements
        aid = str(params.get("automation_id") or "").strip().lower()
        eid = str(params.get("element_id") or "").strip().lower()
        name = str(params.get("name") or params.get("target") or params.get("ocr_text") or "").strip().lower()
        ctype = str(params.get("control_type") or "").strip().lower()

        if eid:
            for e in pool:
                if e.element_id.lower() == eid:
                    return e
        if aid:
            for e in pool:
                if e.automation_id.lower() == aid:
                    return e
        if name:
            for e in pool:
                if e.name.lower() == name:
                    return e
            for e in pool:
                if name in e.name.lower() or e.name.lower() in name:
                    return e
        if ctype:
            for e in pool:
                if e.control_type.lower() == ctype:
                    return e
        return None

    def _safe_sandbox_path(self, requested_path: str) -> pathlib.Path:
        raw = (requested_path or "relatorio.txt").strip()
        p = pathlib.Path(raw)
        if not p.is_absolute():
            cand = (self.workspace_root / p).resolve()
        else:
            cand = p.resolve()
            temp_root = pathlib.Path(tempfile.gettempdir()).resolve()
            allowed = False
            for root in (self.workspace_root, temp_root):
                try:
                    cand.relative_to(root)
                    allowed = True
                    break
                except ValueError:
                    continue
            if not allowed:
                cand = (self.workspace_root / p.name).resolve()
        cand.parent.mkdir(parents=True, exist_ok=True)
        return cand

    def execute_action(
        self,
        action_type: str,
        params: dict[str, Any],
        *,
        session_id: str | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        act = (action_type or "").strip().lower()
        with self._lock:
            if act in ("open_app", "start", "launch"):
                app = str(params.get("app") or params.get("exe_path") or params.get("name") or "notepad")
                for w in self._windows.values():
                    if not w.crashed and (
                        app.lower() in w.app_name.lower()
                        or app.lower() in w.window_title.lower()
                        or ("bloco" in app.lower() and "notepad" in w.app_name.lower())
                    ):
                        for other in self._windows.values():
                            other.focused = other.session_id == w.session_id
                        self._active_session_id = w.session_id
                        w.version += 1
                        return {"ok": True, "session_id": w.session_id, "reused": True, "window_title": w.window_title}
                sid = self.spawn_app(app, title=params.get("title"), focus=True)
                w = self._windows[sid]
                return {"ok": True, "session_id": sid, "reused": False, "window_title": w.window_title}

            win = self._resolve_window(session_id or params.get("session_id"))
            if win.crashed:
                raise CrashDetectedError(f"Aplicacao '{win.app_name}' encerrou inesperadamente (crash).")
            if not win.responsive and act not in ("focus", "activate", "stop", "wait", "wait_for"):
                raise TimeoutError(f"Janela '{win.window_title}' esta travada (nao responsiva).")

            if act in ("focus", "activate", "window_focus"):
                target_title = str(params.get("title") or params.get("app") or "").strip().lower()
                if target_title:
                    for w in self._windows.values():
                        if target_title in w.window_title.lower() or target_title in w.app_name.lower():
                            win = w
                            break
                for other in self._windows.values():
                    other.focused = other.session_id == win.session_id
                self._active_session_id = win.session_id
                win.focused = True
                win.version += 1
                return {"ok": True, "session_id": win.session_id, "window_title": win.window_title, "focused": True}

            if act == "dismiss_dialog":
                prev = win.active_dialog
                win.active_dialog = None
                win.dialog_elements = []
                win.version += 1
                return {"ok": True, "dismissed_dialog": prev}

            if act in ("wait", "wait_for"):
                dur = min(float(params.get("seconds", 0.05)), 0.5)
                if dur > 0:
                    time.sleep(dur)
                return {"ok": True, "responsive": win.responsive, "window_title": win.window_title}

            if act in ("click", "double_click", "right_click", "menu"):
                if win.active_dialog and str(params.get("name") or params.get("target") or "").strip().lower() in ("ok", "cancelar", "fechar", "confirmar", "salvar"):
                    choice = str(params.get("name") or params.get("target") or "OK")
                    prev_dlg = win.active_dialog
                    if prev_dlg == "Salvar Como" and choice.lower() in ("salvar", "ok"):
                        path_el = next((e for e in win.dialog_elements if e.control_type == "Edit"), None)
                        fpath = self._safe_sandbox_path(path_el.value if path_el and path_el.value else "relatorio.txt")
                        fpath.write_text(win.document_text, encoding="utf-8")
                        win.saved_files.append(str(fpath))
                        win.window_title = f"{fpath.name} - Bloco de Notas"
                    win.active_dialog = None
                    win.dialog_elements = []
                    win.version += 1
                    return {"ok": True, "clicked": choice, "closed_dialog": prev_dlg, "saved_files": list(win.saved_files)}

                el = self._find_element(win, params)
                if el is None:
                    raise ElementNotFoundError(
                        f"Elemento nao encontrado na janela '{win.window_title}': {params}",
                        details={"window": win.window_title, "query": params},
                    )
                if not el.enabled:
                    raise InvalidArgumentError(f"Elemento '{el.name}' esta desabilitado.")
                win.last_action = f"{act}:{el.name}"
                if "salvar" in el.name.lower() or "arquivo" in el.name.lower():
                    win.active_dialog = "Salvar Como"
                    win.dialog_elements = [
                        _mk_el("dlg_path", "Nome do arquivo", "Edit", "SavePathEdit", "Edit", "relatorio.txt", [272, 240, 680, 274]),
                        _mk_el("dlg_save", "Salvar", "Button", "DialogSaveBtn", "Button", "", [510, 286, 595, 320]),
                        _mk_el("dlg_cancel", "Cancelar", "Button", "DialogCancelBtn", "Button", "", [605, 286, 695, 320]),
                    ]
                elif el.automation_id == "BtnNewEntry" or "lancamento" in el.name.lower():
                    win.active_dialog = "Novo Lancamento"
                    win.dialog_elements = [
                        _mk_el("dlg_desc", "Descricao", "Edit", "EntryDesc", "Edit", "", [272, 240, 680, 274]),
                        _mk_el("dlg_ok", "OK", "Button", "DialogOk", "Button", "", [510, 286, 595, 320]),
                    ]
                elif "sete" in el.name.lower():
                    disp = next((e for e in win.elements if e.automation_id == "CalculatorResults"), None)
                    if disp:
                        disp.value = "7" if disp.value in ("", "0") else disp.value + "7"
                elif "excluir" in el.name.lower():
                    win.last_action = "deleted_record"
                win.version += 1
                return {"ok": True, "clicked": el.name, "element_id": el.element_id, "active_dialog": win.active_dialog}

            if act in ("type", "type_text", "set_value"):
                text = str(params.get("text") if "text" in params else params.get("value", ""))
                el = self._find_element(win, params)
                if el is None:
                    el = next((e for e in (win.dialog_elements + win.elements) if e.control_type == "Edit" and e.enabled), None)
                if el is None:
                    raise ElementNotFoundError(f"Nenhum campo de texto editavel encontrado em '{win.window_title}'.")
                el.value = text if bool(params.get("clear_first", True)) else (el.value + text)
                if el.element_id == "ed_main":
                    win.document_text = el.value
                win.last_action = f"type:{el.name}"
                win.version += 1
                return {"ok": True, "element_id": el.element_id, "element_name": el.name, "value": el.value}

            if act in ("hotkey", "shortcut", "key", "keys"):
                keys = str(params.get("keys") or params.get("shortcut") or "").strip().lower()
                if keys in ("ctrl+s", "^s"):
                    win.active_dialog = "Salvar Como"
                    win.dialog_elements = [
                        _mk_el("dlg_path", "Nome do arquivo", "Edit", "SavePathEdit", "Edit", "relatorio.txt", [272, 240, 680, 274]),
                        _mk_el("dlg_save", "Salvar", "Button", "DialogSaveBtn", "Button", "", [510, 286, 595, 320]),
                    ]
                elif keys in ("esc", "escape"):
                    win.active_dialog = None
                    win.dialog_elements = []
                elif keys in ("enter", "return") and win.active_dialog == "Salvar Como":
                    path_el = next((e for e in win.dialog_elements if e.control_type == "Edit"), None)
                    fpath = self._safe_sandbox_path(path_el.value if path_el and path_el.value else "relatorio.txt")
                    fpath.write_text(win.document_text, encoding="utf-8")
                    win.saved_files.append(str(fpath))
                    win.window_title = f"{fpath.name} - Bloco de Notas"
                    win.active_dialog = None
                    win.dialog_elements = []
                win.version += 1
                return {"ok": True, "keys": keys, "active_dialog": win.active_dialog, "saved_files": list(win.saved_files)}

            if act in ("save_file", "write_file", "save"):
                target_path = str(params.get("path") or params.get("file_path") or "relatorio.txt")
                content = str(params.get("content") if "content" in params else win.document_text)
                fpath = self._safe_sandbox_path(target_path)
                fpath.write_text(content, encoding="utf-8")
                win.document_text = content
                win.saved_files.append(str(fpath))
                win.active_dialog = None
                win.dialog_elements = []
                if "notepad" in win.app_name.lower():
                    win.window_title = f"{fpath.name} - Bloco de Notas"
                win.version += 1
                return {"ok": True, "file_path": str(fpath), "bytes_written": len(content.encode("utf-8"))}

            if act in ("delete_file", "remove_file"):
                target_path = str(params.get("path") or params.get("file_path") or "")
                fpath = self._safe_sandbox_path(target_path)
                existed = fpath.exists()
                if existed and fpath.is_file():
                    fpath.unlink()
                win.version += 1
                return {"ok": True, "deleted": existed, "file_path": str(fpath)}

            if act == "stop":
                del self._windows[win.session_id]
                if self._active_session_id == win.session_id:
                    self._active_session_id = next(iter(self._windows), None)
                return {"ok": True, "closed_session": win.session_id}

            if act in ("observe", "perceive", "verify", "read_text", "inspect"):
                snap = self.capture_snapshot(win.session_id)
                return {"ok": True, "window_title": snap.window_title, "element_count": len(snap.elements)}

            raise InvalidArgumentError(f"Acao '{action_type}' nao reconhecida pelo VirtualDesktopAdapter.")
