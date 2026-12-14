# -*- coding: utf-8 -*-
"""Visual & functional assertion engine (window, control, text/OCR, perceptual diff/SSIM, template, layout lint, no-crash)."""
from __future__ import annotations

import pathlib
import time
from typing import Any, TYPE_CHECKING

from win_gui_agent.audits import run_a11y_audit, run_responsive_audit
from win_gui_agent.crash import decode_exit_code, detect_crashes_in_windows, detect_hung_windows
from win_gui_agent.grounding import collect_elements, resolve_element
from win_gui_agent.linter import lint_window_layout
from win_gui_agent.vision import (
    compare_images,
    detect_dynamic_rects,
    find_template_in_image,
    find_text_in_ocr,
    run_windows_ocr,
)
from win_gui_agent.win32_backend import capture_window_image, enum_all_windows, norm_label, select_window

if TYPE_CHECKING:
    from win_gui_agent.daemon import GuiSessionController


def evaluate_assertion(controller: "GuiSessionController", spec: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a declarative GUI or visual assertion against the live session."""
    kind = str(spec.get("kind") or spec.get("type") or "").strip().lower()
    if not kind:
        raise ValueError(
            "Assertion requires 'kind' (window_exists, window_gone, control_exists, control_text, "
            "control_enabled, text_visible, visual_match, template_match, layout_clean, no_crash)."
        )

    pids = controller._active_pids()
    wins = enum_all_windows(pids=pids) if pids else []

    if kind == "no_crash":
        alive = controller._is_target_alive()
        check_hang = bool(spec.get("check_hang", False))
        crashes = detect_crashes_in_windows(wins, target_pids=pids, check_hang=check_hang) if alive else []
        passed = alive and not crashes
        exit_info = decode_exit_code(controller.proc.poll()) if (not alive and controller.proc is not None) else None
        msg = "Processo ativo sem crashes." if passed else (
            f"Processo alvo encerrou inesperadamente ({exit_info['name']} {exit_info['hex']})."
            if (not alive and exit_info and exit_info.get("hex"))
            else ("Processo alvo encerrou inesperadamente." if not alive else f"Detectados {len(crashes)} erros/crashes.")
        )
        return {
            "passed": passed,
            "kind": kind,
            "message": msg,
            "details": {"alive": alive, "crashes": crashes, "exit_info": exit_info},
        }

    if kind == "no_hang":
        alive = controller._is_target_alive()
        timeout_ms = int(spec.get("hang_timeout_ms", 1000))
        hung = detect_hung_windows(wins, timeout_ms=timeout_ms) if alive else []
        passed = alive and not hung
        msg = "Todas as janelas respondendo normalmente." if passed else (
            "Processo alvo nao esta ativo." if not alive else f"Detectadas {len(hung)} janelas congeladas (hang)."
        )
        return {"passed": passed, "kind": kind, "message": msg, "details": {"alive": alive, "hung_windows": hung}}

    if kind == "perf_budget":
        eval_res = controller.perf.evaluate_budget(spec, current_pids=pids)
        msg = (
            "Metricas de recursos dentro do orcamento."
            if eval_res["passed"]
            else "Violacoes de performance: " + "; ".join(eval_res["violations"])
        )
        return {"passed": eval_res["passed"], "kind": kind, "message": msg, "details": eval_res}

    if kind in ("window_exists", "window_gone"):
        cls = spec.get("window_cls") or spec.get("cls")
        title = spec.get("window_title") or spec.get("title")
        matched = [
            w
            for w in wins
            if (not cls or cls.lower() in w["cls"].lower())
            and (not title or title.lower() in w["title"].lower())
        ]
        if kind == "window_exists":
            passed = bool(matched)
            msg = f"Janela encontrada ({len(matched)})." if passed else f"Janela nao encontrada (cls={cls!r}, title={title!r})."
        else:
            passed = not bool(matched)
            msg = "Janela ausente conforme esperado." if passed else f"Janela ainda aberta: {[w['title'] for w in matched]}."
        return {"passed": passed, "kind": kind, "message": msg, "details": {"matched_count": len(matched), "windows": matched}}

    w = select_window(
        pids,
        hwnd=spec.get("hwnd"),
        cls=spec.get("window_cls") or spec.get("cls"),
        title=spec.get("window_title") or spec.get("title"),
        ignore_classes=controller.profile.ignore_window_classes if controller.profile else (),
    )

    if kind in ("control_exists", "control_text", "control_enabled"):
        elements, _, _ = collect_elements(w["hwnd"], max_depth=5, max_nodes=140, include_text_labels=True)
        controller._elements_cache[w["hwnd"]] = elements
        try:
            el, how = resolve_element(
                elements,
                ref=spec.get("ref"),
                name=spec.get("name"),
                automation_id=spec.get("automation_id"),
                control_type=spec.get("control_type"),
                child_hwnd=spec.get("child_hwnd"),
                child_idx=spec.get("child_idx"),
            )
        except RuntimeError as exc:
            return {"passed": False, "kind": kind, "message": str(exc), "details": {"window": w["cls"]}}

        if kind == "control_exists":
            return {"passed": True, "kind": kind, "message": f"Controle encontrado via {how}.", "details": {"element": el}}

        if kind == "control_enabled":
            expected = bool(spec.get("expected", True))
            actual = bool(el.get("enabled", True))
            passed = actual == expected
            return {
                "passed": passed,
                "kind": kind,
                "message": f"enabled={actual} (esperado {expected}).",
                "details": {"element": el, "expected": expected, "actual": actual},
            }

        expected_txt = str(spec.get("expected", ""))
        exact = bool(spec.get("exact", False))
        actual_txt = str(el.get("text") or el.get("name") or "")
        passed = (
            norm_label(actual_txt) == norm_label(expected_txt)
            if exact
            else norm_label(expected_txt) in norm_label(actual_txt)
        )
        return {
            "passed": passed,
            "kind": kind,
            "message": f"Texto {'confere' if passed else 'diverge'}: atual={actual_txt!r}, esperado={expected_txt!r}.",
            "details": {"element": el, "actual": actual_txt, "expected": expected_txt, "exact": exact},
        }

    if kind == "text_visible":
        expected = str(spec.get("text") or spec.get("expected") or "")
        if not expected:
            raise ValueError("Assertion 'text_visible' requires 'text' or 'expected'.")
        needle = norm_label(expected)
        use_ocr = bool(spec.get("use_ocr", False))
        ocr_fallback = bool(spec.get("ocr_fallback", True))

        if not use_ocr:
            elements, _, _ = collect_elements(w["hwnd"], max_depth=5, max_nodes=160, include_text_labels=True)
            if needle in norm_label(w.get("title", "")):
                return {"passed": True, "kind": kind, "message": f"Texto {expected!r} encontrado no titulo da janela.", "details": {"source": "window_title"}}
            for el in elements:
                if needle in norm_label(el.get("text", "")) or needle in norm_label(el.get("name", "")):
                    return {
                        "passed": True,
                        "kind": kind,
                        "message": f"Texto {expected!r} encontrado em controle ref={el.get('ref')}.",
                        "details": {"source": "control", "element": el},
                    }

        if use_ocr or ocr_fallback:
            _, _, img = capture_window_image(w["hwnd"], crop_dwm=True)
            ocr_res = run_windows_ocr(img, lang=str(spec.get("lang", "auto")))
            matches = find_text_in_ocr(ocr_res, expected)
            if matches:
                return {
                    "passed": True,
                    "kind": kind,
                    "message": f"Texto {expected!r} encontrado via Windows OCR ({len(matches)} ocorrencias).",
                    "details": {"source": "ocr", "matches": matches[:10]},
                }
            return {
                "passed": False,
                "kind": kind,
                "message": f"Texto {expected!r} nao encontrado na janela (Win32/UIA/OCR).",
                "details": {"source": "ocr", "ocr_text_preview": ocr_res.get("text", "")[:400]},
            }

        return {"passed": False, "kind": kind, "message": f"Texto {expected!r} nao encontrado em controles Win32/UIA.", "details": {}}

    if kind == "visual_match":
        baseline = spec.get("baseline")
        if not baseline:
            raise ValueError("Assertion 'visual_match' requires 'baseline' path.")
        baseline_path = pathlib.Path(str(baseline))
        _, _, cur_img = capture_window_image(w["hwnd"], crop_dwm=bool(spec.get("crop_dwm", True)))
        cur_shot = controller._next_shot_path(w["cls"], "assert_cur")
        cur_img.save(cur_shot)

        if not baseline_path.is_file():
            if spec.get("update_baseline", False):
                baseline_path.parent.mkdir(parents=True, exist_ok=True)
                cur_img.save(baseline_path)
                return {
                    "passed": True,
                    "kind": kind,
                    "message": f"Baseline criada em {baseline_path}.",
                    "details": {"baseline": str(baseline_path), "created": True, "screenshot": str(cur_shot)},
                }
            raise FileNotFoundError(f"Imagem baseline nao encontrada: {baseline_path}")

        ignore_rects = list(spec.get("ignore_rects") or [])
        auto_masked: list[list[int]] = []
        if spec.get("auto_mask_dynamic"):
            time.sleep(0.35)
            _, _, cur_img2 = capture_window_image(w["hwnd"], crop_dwm=bool(spec.get("crop_dwm", True)))
            auto_masked = detect_dynamic_rects([cur_img, cur_img2], channel_tolerance=int(spec.get("channel_tolerance", 8)))
            ignore_rects.extend(auto_masked)

        diff_out = controller._next_shot_path(w["cls"], "diff")
        cmp = compare_images(
            baseline=baseline_path,
            current=cur_img,
            max_diff_ratio=float(spec.get("max_diff_ratio", 0.01)),
            channel_tolerance=int(spec.get("channel_tolerance", 8)),
            ignore_rects=ignore_rects or None,
            diff_out_path=diff_out,
            max_shift_px=int(spec.get("max_shift_px", 0)),
            min_ssim=float(spec["min_ssim"]) if spec.get("min_ssim") is not None else None,
        )
        msg = (
            f"Visual match OK (diff={cmp['diff_ratio'] * 100:.2f}%, SSIM={cmp['ssim']:.3f})."
            if cmp["passed"]
            else f"Regressao visual detectada (diff={cmp['diff_ratio'] * 100:.2f}%, SSIM={cmp['ssim']:.3f})."
        )
        return {
            "passed": cmp["passed"],
            "kind": kind,
            "message": msg,
            "details": {**cmp, "auto_masked_rects": auto_masked, "screenshot": str(cur_shot), "baseline": str(baseline_path)},
        }

    if kind == "template_match":
        tpl = spec.get("template") or spec.get("image")
        if not tpl:
            raise ValueError("Assertion 'template_match' requires 'template' image path.")
        _, _, cur_img = capture_window_image(w["hwnd"], crop_dwm=bool(spec.get("crop_dwm", True)))
        res = find_template_in_image(
            cur_img,
            str(tpl),
            threshold=float(spec.get("threshold", 0.85)),
            multi_scale=bool(spec.get("multi_scale", False)),
            scales=spec.get("scales"),
        )
        passed = bool(res["found"])
        msg = (
            f"Template encontrado (score={res['best_score']:.3f})."
            if passed
            else f"Template nao encontrado (melhor score={res['best_score']:.3f} < {res['threshold']})."
        )
        return {"passed": passed, "kind": kind, "message": msg, "details": res}

    if kind == "layout_clean":
        _, _, img = capture_window_image(w["hwnd"], crop_dwm=True)
        elements, _, _ = collect_elements(w["hwnd"], max_depth=5, max_nodes=140, include_text_labels=True)
        ocr_res = run_windows_ocr(img) if spec.get("use_ocr", False) else None
        lint_out = controller._next_shot_path(w["cls"], "lint")
        lres = lint_window_layout(
            w,
            elements,
            img,
            ocr_result=ocr_res,
            out_path=lint_out,
            check_contrast=bool(spec.get("check_contrast", True)),
            check_alignment=bool(spec.get("check_alignment", True)),
        )
        strict = bool(spec.get("strict", False))
        passed = (lres["error_count"] == 0) and (not strict or lres["warning_count"] == 0)
        msg = (
            f"Layout limpo ({lres['elements_checked']} controles verificados)."
            if passed
            else f"Problemas de layout: {lres['error_count']} erros, {lres['warning_count']} avisos."
        )
        return {"passed": passed, "kind": kind, "message": msg, "details": {**lres, "diff_png": lres.get("lint_png")}}

    if kind == "responsive_clean":
        rres = run_responsive_audit(
            controller,
            w,
            viewports=spec.get("viewports"),
            use_ocr=bool(spec.get("use_ocr", False)),
            restore_original=bool(spec.get("restore_original", True)),
        )
        strict = bool(spec.get("strict", False))
        passed = (rres["total_errors"] == 0) and (not strict or rres["total_warnings"] == 0)
        msg = (
            f"Layout responsivo limpo em {rres['viewports_tested']} resolucoes."
            if passed
            else f"Problemas responsivos: {rres['total_errors']} erros, {rres['total_warnings']} avisos."
        )
        return {"passed": passed, "kind": kind, "message": msg, "details": rres}

    if kind == "a11y_clean":
        ares = run_a11y_audit(
            w,
            max_tabs=int(spec.get("max_tabs", 25)),
            check_tab_order=bool(spec.get("check_tab_order", True)),
        )
        strict = bool(spec.get("strict", False))
        passed = (ares["error_count"] == 0) and (not strict or ares["warning_count"] == 0)
        msg = (
            f"Acessibilidade OK ({ares['interactive_count']} controles, {ares['unique_tab_stops']} paradas de TAB)."
            if passed
            else f"Problemas a11y: {ares['error_count']} erros, {ares['warning_count']} avisos."
        )
        return {"passed": passed, "kind": kind, "message": msg, "details": ares}

    raise ValueError(f"Tipo de assercao desconhecido: {kind!r}")
