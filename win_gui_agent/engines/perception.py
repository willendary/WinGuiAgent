# -*- coding: utf-8 -*-
"""Perception Engine: multi-source UI observation (UIA/Win32 + OCR + optional AI Vision) and adaptive element resolution."""
from __future__ import annotations

from dataclasses import dataclass, field
import difflib
import time
from typing import Any

from win_gui_agent.ai.context import ContextEngineer
from win_gui_agent.ai.providers import ProviderRouter
from win_gui_agent.core.contracts import UIElement, UIStateSnapshot
from win_gui_agent.engines.adapter import GuiBackendAdapter


@dataclass
class ElementMatch:
    element: UIElement
    confidence: float
    strategy: str  # "automation_id" | "exact_name" | "fuzzy_name" | "control_type" | "ocr" | "ai_vision"
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "element": self.element.to_dict(),
            "confidence": round(self.confidence, 3),
            "strategy": self.strategy,
            "reason": self.reason,
        }


@dataclass
class StateDiff:
    changed: bool
    window_changed: bool = False
    dialog_changed: bool = False
    screenshot_changed: bool = False
    added_elements: list[str] = field(default_factory=list)
    removed_elements: list[str] = field(default_factory=list)
    value_changes: dict[str, tuple[str, str]] = field(default_factory=dict)
    ocr_changed: bool = False
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "changed": self.changed,
            "window_changed": self.window_changed,
            "dialog_changed": self.dialog_changed,
            "screenshot_changed": self.screenshot_changed,
            "added_elements": self.added_elements,
            "removed_elements": self.removed_elements,
            "value_changes": {k: {"before": v[0], "after": v[1]} for k, v in self.value_changes.items()},
            "ocr_changed": self.ocr_changed,
            "summary": self.summary,
        }


class PerceptionEngine:
    """Combines accessibility tree, Win32 state, OCR, and optional AI vision with short-TTL snapshot caching."""

    def __init__(
        self,
        adapter: GuiBackendAdapter,
        *,
        provider_router: ProviderRouter | None = None,
        context_engineer: ContextEngineer | None = None,
        cache_ttl_s: float = 0.75,
    ) -> None:
        self.adapter = adapter
        self.provider_router = provider_router or ProviderRouter()
        self.context_engineer = context_engineer or ContextEngineer()
        self.cache_ttl_s = max(0.0, float(cache_ttl_s))
        self._cache: dict[str, tuple[float, UIStateSnapshot]] = {}

    def invalidate_cache(self, session_id: str | None = None) -> None:
        if session_id is None:
            self._cache.clear()
        else:
            self._cache.pop(session_id, None)

    def observe(self, session_id: str | None = None, *, force_refresh: bool = False, include_ocr: bool = True) -> UIStateSnapshot:
        cache_key = session_id or "__active__"
        now = time.monotonic()
        if not force_refresh and self.cache_ttl_s > 0:
            cached = self._cache.get(cache_key)
            if cached and (now - cached[0]) <= self.cache_ttl_s:
                return cached[1]
        snap = self.adapter.capture_snapshot(session_id, include_ocr=include_ocr)
        self._cache[cache_key] = (now, snap)
        return snap

    def list_windows(self) -> list[dict[str, Any]]:
        return self.adapter.list_windows()

    def locate_element_adaptive(
        self,
        snapshot: UIStateSnapshot,
        *,
        name: str = "",
        automation_id: str = "",
        control_type: str = "",
        ocr_text: str = "",
        allow_disabled: bool = False,
        use_ai_fallback: bool = True,
    ) -> list[ElementMatch]:
        """Multi-signal adaptive element localization ranked by confidence (never coordinates-only)."""
        matches: list[ElementMatch] = []
        target_aid = automation_id.strip().lower()
        target_name = (name or ocr_text).strip().lower()
        target_type = control_type.strip().lower()

        for el in snapshot.elements:
            if not allow_disabled and not el.enabled:
                continue
            if not el.visible:
                continue

            if target_aid and el.automation_id.strip().lower() == target_aid:
                matches.append(ElementMatch(el, 0.99, "automation_id", f"Correspondencia exata de automation_id='{el.automation_id}'."))
                continue

            el_name_l = el.name.strip().lower()
            if target_name and el_name_l:
                if el_name_l == target_name:
                    conf = 0.96 if (not target_type or el.control_type.lower() == target_type) else 0.90
                    matches.append(ElementMatch(el, conf, "exact_name", f"Nome exato '{el.name}'."))
                    continue
                if target_name in el_name_l or el_name_l in target_name:
                    conf = 0.84 if (not target_type or el.control_type.lower() == target_type) else 0.78
                    matches.append(ElementMatch(el, conf, "fuzzy_name", f"Correspondencia parcial '{el.name}'."))
                    continue
                ratio = difflib.SequenceMatcher(None, target_name, el_name_l).ratio()
                if ratio >= 0.58:
                    matches.append(ElementMatch(el, round(0.55 + ratio * 0.30, 3), "fuzzy_name", f"Similaridade lexical ({ratio:.2f}) com '{el.name}'."))
                    continue

            if target_type and el.control_type.strip().lower() == target_type and not target_name:
                matches.append(ElementMatch(el, 0.72, "control_type", f"Tipo de controle '{el.control_type}'."))

        if not matches and target_name and target_name in snapshot.ocr_text.lower():
            for el in snapshot.elements:
                if el.enabled and (target_name in el.value.lower() or target_name in el.name.lower()):
                    matches.append(ElementMatch(el, 0.70, "ocr", "Texto encontrado via OCR + elemento associado."))
                    break

        if not matches and use_ai_fallback and self.provider_router.has_ai("vision") and (target_name or target_type):
            prov = self.provider_router.get("vision")
            query = f"name={name!r}, control_type={control_type!r}, automation_id={automation_id!r}"
            ctx = self.context_engineer.build_vision_context(query=query, snapshot=snapshot)
            try:
                resp = prov.generate_structured(ctx.user_prompt, system_prompt=ctx.system_prompt)
                self.provider_router.record_usage(resp.usage)
                data = resp.structured if isinstance(resp.structured, dict) else {}
                if data.get("found"):
                    ai_name = str(data.get("element_name") or "").strip().lower()
                    for el in snapshot.elements:
                        if el.name.strip().lower() == ai_name:
                            conf = min(0.92, max(0.45, float(data.get("confidence", 0.75))))
                            matches.append(ElementMatch(el, conf, "ai_vision", str(data.get("reasoning") or "Identificado por IA de visao.")))
                            break
            except Exception:
                pass

        matches.sort(key=lambda m: m.confidence, reverse=True)
        return matches

    def detect_changes(self, before: UIStateSnapshot, after: UIStateSnapshot) -> StateDiff:
        window_changed = (before.window_title != after.window_title) or (before.app_name != after.app_name)
        b_dlg = before.dialogs[0].get("title") if before.dialogs else None
        a_dlg = after.dialogs[0].get("title") if after.dialogs else None
        dialog_changed = b_dlg != a_dlg
        screenshot_changed = bool(before.state_hash and after.state_hash and before.state_hash != after.state_hash)
        ocr_changed = before.ocr_text != after.ocr_text

        before_map = {e.element_id: e for e in before.elements}
        after_map = {e.element_id: e for e in after.elements}
        added = [after_map[k].name or k for k in after_map if k not in before_map]
        removed = [before_map[k].name or k for k in before_map if k not in after_map]
        val_changes: dict[str, tuple[str, str]] = {}
        for k, a_el in after_map.items():
            b_el = before_map.get(k)
            if b_el is not None and b_el.value != a_el.value:
                val_changes[a_el.name or k] = (
                    "***" if b_el.is_password else b_el.value,
                    "***" if a_el.is_password else a_el.value,
                )

        changed = any([window_changed, dialog_changed, screenshot_changed, ocr_changed, added, removed, val_changes])
        reasons: list[str] = []
        if window_changed:
            reasons.append(f"janela '{before.window_title}' -> '{after.window_title}'")
        if dialog_changed:
            reasons.append(f"dialogo '{b_dlg}' -> '{a_dlg}'")
        if val_changes:
            reasons.append(f"{len(val_changes)} campo(s) alterado(s)")
        if added or removed:
            reasons.append(f"+{len(added)}/-{len(removed)} elementos")
        if not reasons and screenshot_changed:
            reasons.append("hash visual alterado")
        return StateDiff(
            changed=changed,
            window_changed=window_changed,
            dialog_changed=dialog_changed,
            screenshot_changed=screenshot_changed,
            added_elements=added,
            removed_elements=removed,
            value_changes=val_changes,
            ocr_changed=ocr_changed,
            summary="; ".join(reasons) if reasons else "Nenhuma mudanca observada.",
        )

    def analyze_ui_summary(self, snapshot: UIStateSnapshot) -> dict[str, Any]:
        by_type: dict[str, int] = {}
        disabled: list[str] = []
        for el in snapshot.elements:
            by_type[el.control_type] = by_type.get(el.control_type, 0) + 1
            if not el.enabled:
                disabled.append(el.name or el.element_id)
        return {
            "app_name": snapshot.app_name,
            "window_title": snapshot.window_title,
            "responsive": snapshot.is_responding,
            "active_dialog": snapshot.dialogs[0].get("title") if snapshot.dialogs else None,
            "total_elements": len(snapshot.elements),
            "control_types": by_type,
            "disabled_elements": disabled,
        }
