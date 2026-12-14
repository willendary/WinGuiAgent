# -*- coding: utf-8 -*-
"""Automatic Visual Layout Linter (overlap, clipping, truncation, misalignment, low contrast, tiny targets)."""
from __future__ import annotations

import pathlib
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from win_gui_agent.win32_backend import norm_label


def _intersection_area(a: list[int], b: list[int]) -> int:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    return max(0, ix2 - ix1) * max(0, iy2 - iy1)


def _area(r: list[int]) -> int:
    return max(0, r[2] - r[0]) * max(0, r[3] - r[1])


def _rel_luminance(rgb: np.ndarray) -> np.ndarray:
    c = rgb.astype(np.float64) / 255.0
    lin = np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * lin[:, 0] + 0.7152 * lin[:, 1] + 0.0722 * lin[:, 2]


def _estimate_contrast_ratio(img: Image.Image, rel_rect: list[int]) -> float | None:
    """Estimate WCAG foreground-vs-background contrast inside a control box via luminance quantiles."""
    w, h = img.size
    x1 = max(0, min(w - 1, int(rel_rect[0]) + 2))
    y1 = max(0, min(h - 1, int(rel_rect[1]) + 2))
    x2 = max(x1 + 1, min(w, int(rel_rect[2]) - 2))
    y2 = max(y1 + 1, min(h, int(rel_rect[3]) - 2))
    if x2 - x1 < 6 or y2 - y1 < 6:
        return None
    patch = np.asarray(img.crop((x1, y1, x2, y2)).convert("RGB")).reshape(-1, 3)
    if patch.shape[0] < 16:
        return None
    lum = _rel_luminance(patch)
    lo = float(np.percentile(lum, 5))
    hi = float(np.percentile(lum, 95))
    return round((hi + 0.05) / (lo + 0.05), 2)


def _is_chrome_control(el: dict[str, Any]) -> bool:
    """Exclude OS title bar chrome (Minimize/Maximize/Close/System) from layout linting."""
    nm = norm_label(el.get("name") or "")
    rel = el.get("rel_rect") or [0, 0, 0, 0]
    if rel[1] <= 32 and nm in ("minimizar", "maximizar", "fechar", "minimize", "maximize", "close", "sistema", "system", "restaurar", "restore"):
        return True
    return False


def lint_window_layout(
    window_info: dict[str, Any],
    elements: list[dict[str, Any]],
    img: Image.Image,
    ocr_result: dict[str, Any] | None = None,
    out_path: pathlib.Path | None = None,
    check_contrast: bool = True,
    check_alignment: bool = True,
) -> dict[str, Any]:
    """Run automated visual QA checks on a window without requiring a baseline screenshot."""
    win_w, win_h = img.size
    issues: list[dict[str, Any]] = []
    body_els = [e for e in elements if e.get("rel_rect") and not _is_chrome_control(e)]

    # 1. Out-of-bounds / clipped controls & tiny click targets
    for el in body_els:
        r = [int(v) for v in el["rel_rect"]]
        ew, eh = r[2] - r[0], r[3] - r[1]
        if r[0] < -3 or r[1] < -3 or r[2] > win_w + 3 or r[3] > win_h + 3:
            issues.append(
                {
                    "rule": "out_of_bounds",
                    "severity": "error",
                    "refs": [el.get("ref")],
                    "rect": r,
                    "message": f"Controle ref={el.get('ref')} ({el.get('name') or el.get('cls')}) ultrapassa os limites da janela ({win_w}x{win_h}).",
                }
            )
        if el.get("enabled", True) and (ew < 12 or eh < 12) and ew > 0 and eh > 0:
            issues.append(
                {
                    "rule": "tiny_target",
                    "severity": "warning",
                    "refs": [el.get("ref")],
                    "rect": r,
                    "message": f"Alvo clicavel muito pequeno ({ew}x{eh}px) em ref={el.get('ref')}.",
                }
            )

    # 2. Overlapping sibling controls (excluding parent/child containment)
    for i in range(len(body_els)):
        a = body_els[i]
        ra = [int(v) for v in a["rel_rect"]]
        aa = _area(ra)
        if aa <= 0:
            continue
        for j in range(i + 1, len(body_els)):
            b = body_els[j]
            rb = [int(v) for v in b["rel_rect"]]
            ab = _area(rb)
            if ab <= 0:
                continue
            inter = _intersection_area(ra, rb)
            if inter <= 0:
                continue
            smaller = min(aa, ab)
            contain_ratio = inter / float(smaller)
            # If one box is almost completely inside the other, it's a container/child pair (not a collision)
            if contain_ratio > 0.85:
                continue
            iou = inter / float(aa + ab - inter)
            if iou >= 0.08:
                issues.append(
                    {
                        "rule": "overlap",
                        "severity": "error",
                        "refs": [a.get("ref"), b.get("ref")],
                        "rect": [min(ra[0], rb[0]), min(ra[1], rb[1]), max(ra[2], rb[2]), max(ra[3], rb[3])],
                        "iou": round(iou, 3),
                        "message": f"Sobreposicao detectada entre ref={a.get('ref')} e ref={b.get('ref')} (IoU={iou:.2f}).",
                    }
                )

    # 3. Text truncation (explicit ellipsis or Win32/UIA text much longer than OCR inside rect)
    for el in body_els:
        txt = (el.get("text") or el.get("name") or "").strip()
        r = [int(v) for v in el["rel_rect"]]
        if not txt or el.get("is_password"):
            continue
        if txt.endswith("...") and len(txt) > 4:
            issues.append(
                {
                    "rule": "text_truncation",
                    "severity": "warning",
                    "refs": [el.get("ref")],
                    "rect": r,
                    "message": f"Texto com reticencias em ref={el.get('ref')}: {txt!r}.",
                }
            )
        elif ocr_result and len(txt) >= 5 and el.get("control_type") in ("ButtonControl", "TextControl", "CheckBoxControl", "TabItemControl"):
            ocr_words: list[str] = []
            for ln in ocr_result.get("lines", []):
                for wd in ln.get("words", []):
                    cx, cy = wd["center"]
                    if r[0] - 4 <= cx <= r[2] + 4 and r[1] - 4 <= cy <= r[3] + 4:
                        ocr_words.append(str(wd["text"]))
            if ocr_words:
                vis_len = len(norm_label(" ".join(ocr_words)))
                exp_len = len(norm_label(txt))
                if exp_len >= 6 and vis_len < exp_len * 0.55:
                    issues.append(
                        {
                            "rule": "text_truncation",
                            "severity": "warning",
                            "refs": [el.get("ref")],
                            "rect": r,
                            "expected_text": txt,
                            "ocr_text": " ".join(ocr_words),
                            "message": f"Possivel truncamento visual em ref={el.get('ref')}: esperado {txt!r}, visivel {' '.join(ocr_words)!r}.",
                        }
                    )

    # 4. Low contrast check on enabled labeled controls
    if check_contrast:
        for el in body_els:
            if not el.get("enabled", True):
                continue
            txt = (el.get("text") or el.get("name") or "").strip()
            if not txt:
                continue
            r = [int(v) for v in el["rel_rect"]]
            ratio = _estimate_contrast_ratio(img, r)
            if ratio is not None and ratio < 2.5:
                issues.append(
                    {
                        "rule": "low_contrast",
                        "severity": "warning",
                        "refs": [el.get("ref")],
                        "rect": r,
                        "contrast_ratio": ratio,
                        "message": f"Baixo contraste estimado ({ratio}:1) em ref={el.get('ref')} ({txt[:30]!r}).",
                    }
                )

    # 5. Subtle row/column misalignment (2..7px jagged offsets between sibling controls)
    if check_alignment:
        seen_pairs: set[tuple[int, int]] = set()
        for i in range(len(body_els)):
            a = body_els[i]
            ra = [int(v) for v in a["rel_rect"]]
            ha, wa = ra[3] - ra[1], ra[2] - ra[0]
            for j in range(i + 1, len(body_els)):
                b = body_els[j]
                rb = [int(v) for v in b["rel_rect"]]
                hb, wb = rb[3] - rb[1], rb[2] - rb[0]
                if _intersection_area(ra, rb) > 0:
                    continue
                pair = (min(i, j), max(i, j))
                if pair in seen_pairs:
                    continue
                dy = abs(ra[1] - rb[1])
                dx = abs(ra[0] - rb[0])
                if 2 <= dy <= 6 and abs(ha - hb) <= 4 and abs(ra[0] - rb[0]) > max(wa, wb) * 0.5:
                    seen_pairs.add(pair)
                    issues.append(
                        {
                            "rule": "misalignment",
                            "severity": "info",
                            "refs": [a.get("ref"), b.get("ref")],
                            "rect": [min(ra[0], rb[0]), min(ra[1], rb[1]), max(ra[2], rb[2]), max(ra[3], rb[3])],
                            "delta_px": dy,
                            "axis": "horizontal_row",
                            "message": f"Desalinhamento vertical de {dy}px na mesma linha entre ref={a.get('ref')} e ref={b.get('ref')}.",
                        }
                    )
                elif 2 <= dx <= 6 and abs(wa - wb) <= 8 and abs(ra[1] - rb[1]) > max(ha, hb) * 0.5:
                    seen_pairs.add(pair)
                    issues.append(
                        {
                            "rule": "misalignment",
                            "severity": "info",
                            "refs": [a.get("ref"), b.get("ref")],
                            "rect": [min(ra[0], rb[0]), min(ra[1], rb[1]), max(ra[2], rb[2]), max(ra[3], rb[3])],
                            "delta_px": dx,
                            "axis": "vertical_column",
                            "message": f"Desalinhamento horizontal de {dx}px na mesma coluna entre ref={a.get('ref')} e ref={b.get('ref')}.",
                        }
                    )

    lint_png_str = None
    if out_path is not None:
        canvas = img.convert("RGB")
        draw = ImageDraw.Draw(canvas)
        sev_colors = {
            "error": (239, 68, 68),
            "warning": (245, 158, 11),
            "info": (56, 189, 248),
        }
        for iss in issues:
            r = iss.get("rect")
            if not r or len(r) != 4:
                continue
            col = sev_colors.get(iss["severity"], (239, 68, 68))
            x1 = max(0, min(win_w - 1, r[0]))
            y1 = max(0, min(win_h - 1, r[1]))
            x2 = max(x1 + 1, min(win_w - 1, r[2]))
            y2 = max(y1 + 1, min(win_h - 1, r[3]))
            draw.rectangle([x1, y1, x2, y2], outline=col, width=2)
            lbl = f"{iss['severity'].upper()}:{iss['rule']}"
            draw.rectangle([x1, max(0, y1 - 14), min(win_w - 1, x1 + len(lbl) * 6 + 6), max(14, y1)], fill=col)
            draw.text((x1 + 3, max(1, y1 - 13)), lbl, fill=(255, 255, 255))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out_path)
        lint_png_str = str(out_path)

    err_n = sum(1 for i in issues if i["severity"] == "error")
    warn_n = sum(1 for i in issues if i["severity"] == "warning")
    info_n = sum(1 for i in issues if i["severity"] == "info")

    return {
        "passed": err_n == 0,
        "window_cls": window_info.get("cls", ""),
        "window_size": [win_w, win_h],
        "elements_checked": len(body_els),
        "error_count": err_n,
        "warning_count": warn_n,
        "info_count": info_n,
        "issues": issues,
        "lint_png": lint_png_str,
    }
