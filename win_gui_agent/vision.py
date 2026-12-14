# -*- coding: utf-8 -*-
"""Visual engine: SoM, Grid, Perceptual Diff (SSIM/Anti-Shift/Dynamic Mask), Multi-scale Alpha FFT Matching, Persistent WinRT OCR, Crop & State Delta."""
from __future__ import annotations

import atexit
from collections import OrderedDict
import hashlib
import json
import os
import pathlib
import queue
import subprocess
import tempfile
import threading
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from win_gui_agent.win32_backend import norm_label

# ---------------------------------------------------------------------------
# Color palette by element category for Set-of-Mark (SoM)
# ---------------------------------------------------------------------------
_CATEGORY_COLORS: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "action": ((14, 165, 233), (2, 132, 199)),     # Button, MenuItem, Hyperlink
    "input": ((16, 185, 129), (5, 150, 105)),      # Edit, Document, ComboBox
    "toggle": ((245, 158, 11), (217, 119, 6)),     # CheckBox, Radio, TabItem, Slider
    "item": ((168, 85, 247), (126, 34, 206)),      # ListItem, TreeItem, DataItem
    "other": ((244, 63, 94), (190, 18, 60)),       # Fallback / custom / OCR control
}


def _classify_element(el: dict[str, Any]) -> str:
    ct = (el.get("control_type") or "").lower()
    cls = (el.get("cls") or "").lower()
    if any(k in ct for k in ("button", "menuitem", "hyperlink", "splitbutton")) or "button" in cls:
        return "action"
    if any(k in ct for k in ("edit", "document", "combobox", "spinner")) or any(k in cls for k in ("edit", "combo", "memo")):
        return "input"
    if any(k in ct for k in ("checkbox", "radiobutton", "tabitem", "slider")) or any(k in cls for k in ("tab", "check")):
        return "toggle"
    if any(k in ct for k in ("listitem", "treeitem", "dataitem", "headeritem")):
        return "item"
    return "other"


def _rects_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def render_annotated_image(
    base_img: Image.Image,
    elements: list[dict[str, Any]],
    show_grid: bool = False,
    grid_step: int = 100,
    out_path: pathlib.Path | None = None,
) -> Image.Image:
    """Render Set-of-Mark numbered bounding boxes and optional coordinate grid onto a copy of base_img."""
    canvas = base_img.convert("RGBA")
    w, h = canvas.size

    if show_grid and grid_step >= 20:
        grid_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(grid_layer)
        for x in range(0, w, grid_step):
            gdraw.line([(x, 0), (x, h)], fill=(56, 189, 248, 85), width=1)
            gdraw.rectangle([x + 1, 0, min(w - 1, x + 32), 13], fill=(15, 23, 42, 195))
            gdraw.text((x + 3, 1), str(x), fill=(186, 230, 253, 255))
        for y in range(grid_step, h, grid_step):
            gdraw.line([(0, y), (w, y)], fill=(56, 189, 248, 85), width=1)
            gdraw.rectangle([0, y + 1, 32, min(h - 1, y + 14)], fill=(15, 23, 42, 195))
            gdraw.text((2, y + 2), str(y), fill=(186, 230, 253, 255))
        canvas = Image.alpha_composite(canvas, grid_layer)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    placed_badges: list[tuple[int, int, int, int]] = []

    for el in elements:
        rel = el.get("rel_rect")
        if not rel or len(rel) != 4:
            continue
        x1 = max(0, min(w - 1, int(rel[0])))
        y1 = max(0, min(h - 1, int(rel[1])))
        x2 = max(0, min(w - 1, int(rel[2])))
        y2 = max(0, min(h - 1, int(rel[3])))
        if x2 <= x1 + 2 or y2 <= y1 + 2:
            continue

        outline_rgb, badge_rgb = _CATEGORY_COLORS[_classify_element(el)]
        draw.rectangle([x1, y1, x2, y2], outline=(*outline_rgb, 235), width=2)

        tag = str(el.get("ref", ""))
        if not tag:
            continue
        bw = max(18, len(tag) * 7 + 8)
        bh = 15
        candidates = [
            (x1, max(0, y1 - bh)),
            (x1 + 1, y1 + 1),
            (max(0, x2 - bw), max(0, y1 - bh)),
            (max(0, x2 - bw), min(h - bh, y2 - bh)),
        ]
        chosen = candidates[0]
        for cx, cy in candidates:
            rect = (cx, cy, cx + bw, cy + bh)
            if not any(_rects_overlap(rect, pb) for pb in placed_badges):
                chosen = (cx, cy)
                break
        bx, by = chosen
        bx = max(0, min(w - bw, bx))
        by = max(0, min(h - bh, by))
        placed_badges.append((bx, by, bx + bw, by + bh))

        draw.rectangle([bx, by, bx + bw, by + bh], fill=(*badge_rgb, 240), outline=(255, 255, 255, 220), width=1)
        draw.text((bx + 4, by + 2), tag, fill=(255, 255, 255, 255))

    result = Image.alpha_composite(canvas, overlay).convert("RGB")
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        result.save(out_path)
    return result


# ---------------------------------------------------------------------------
# Crop / Magnifying Zoom & Smart MCP Scaling
# ---------------------------------------------------------------------------
def crop_window_region(
    img: Image.Image,
    rect: list[int],
    zoom: float = 1.0,
    out_path: pathlib.Path | None = None,
) -> tuple[Image.Image, dict[str, Any]]:
    """Crop a sub-region [x1, y1, x2, y2] with optional magnifying zoom for fine inspection."""
    w, h = img.size
    x1 = max(0, min(w - 1, int(rect[0])))
    y1 = max(0, min(h - 1, int(rect[1])))
    x2 = max(x1 + 1, min(w, int(rect[2])))
    y2 = max(y1 + 1, min(h, int(rect[3])))
    cropped = img.crop((x1, y1, x2, y2))
    z = max(0.25, min(6.0, float(zoom)))
    if abs(z - 1.0) > 1e-3:
        nw = max(1, int(round(cropped.width * z)))
        nh = max(1, int(round(cropped.height * z)))
        cropped = cropped.resize((nw, nh), Image.Resampling.LANCZOS)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cropped.save(out_path)
    return cropped, {
        "source_rect": [x1, y1, x2, y2],
        "zoom": z,
        "output_size": list(cropped.size),
        "screenshot": str(out_path) if out_path else None,
    }


def resize_for_ai_tokens(img: Image.Image, max_width: int = 1280) -> tuple[Image.Image, float]:
    """Downscale huge 4K/1440p captures cleanly for multimodal token savings, returning (img, scale)."""
    if max_width <= 0 or img.width <= max_width:
        return img, 1.0
    scale = max_width / float(img.width)
    nh = max(1, int(round(img.height * scale)))
    return img.resize((max_width, nh), Image.Resampling.LANCZOS), round(scale, 4)


# ---------------------------------------------------------------------------
# Visual Diff, SSIM, Anti-Shift & Dynamic Region Auto-Masking
# ---------------------------------------------------------------------------
def _to_comparable_arrays(img_a: Image.Image, img_b: Image.Image) -> tuple[np.ndarray, np.ndarray, bool]:
    a = img_a.convert("RGB")
    b = img_b.convert("RGB")
    size_mismatch = a.size != b.size
    if size_mismatch:
        tw = max(a.width, b.width)
        th = max(a.height, b.height)
        ca = Image.new("RGB", (tw, th), (15, 23, 42))
        cb = Image.new("RGB", (tw, th), (15, 23, 42))
        ca.paste(a, (0, 0))
        cb.paste(b, (0, 0))
        a, b = ca, cb
    return np.asarray(a, dtype=np.int16), np.asarray(b, dtype=np.int16), size_mismatch


def _box_mean_2d(arr: np.ndarray, win: int = 8) -> np.ndarray:
    """Fast O(N) 2D box filter via summed-area table."""
    h, w = arr.shape
    if h < win or w < win:
        return np.full((1, 1), float(np.mean(arr)), dtype=np.float64)
    ii = np.pad(arr.astype(np.float64), ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
    return (ii[win:, win:] - ii[:-win, win:] - ii[win:, :-win] + ii[:-win, :-win]) / float(win * win)


def compute_ssim(
    img_a: Image.Image | np.ndarray,
    img_b: Image.Image | np.ndarray,
    win: int = 8,
    ignore_rects: list[list[int]] | None = None,
) -> float:
    """Compute perceptual Structural Similarity Index (SSIM) in pure numpy (range [-1, 1], 1 = identical)."""
    if isinstance(img_a, Image.Image) and isinstance(img_b, Image.Image):
        arr_a, arr_b, _ = _to_comparable_arrays(img_a, img_b)
    else:
        arr_a = np.asarray(img_a, dtype=np.int16)
        arr_b = np.asarray(img_b, dtype=np.int16)

    # Convert RGB to Rec.601 luminance
    if arr_a.ndim == 3:
        la = 0.299 * arr_a[:, :, 0] + 0.587 * arr_a[:, :, 1] + 0.114 * arr_a[:, :, 2]
        lb = 0.299 * arr_b[:, :, 0] + 0.587 * arr_b[:, :, 1] + 0.114 * arr_b[:, :, 2]
    else:
        la = arr_a.astype(np.float64)
        lb = arr_b.astype(np.float64)

    if ignore_rects:
        la = la.copy()
        lb = lb.copy()
        h, w = la.shape
        for r in ignore_rects:
            if len(r) == 4:
                x1, y1, x2, y2 = max(0, int(r[0])), max(0, int(r[1])), min(w, int(r[2])), min(h, int(r[3]))
                if x2 > x1 and y2 > y1:
                    lb[y1:y2, x1:x2] = la[y1:y2, x1:x2]

    mu_x = _box_mean_2d(la, win=win)
    mu_y = _box_mean_2d(lb, win=win)
    mu_x2 = mu_x * mu_x
    mu_y2 = mu_y * mu_y
    mu_xy = mu_x * mu_y

    sig_x2 = np.maximum(_box_mean_2d(la * la, win=win) - mu_x2, 0.0)
    sig_y2 = np.maximum(_box_mean_2d(lb * lb, win=win) - mu_y2, 0.0)
    sig_xy = _box_mean_2d(la * lb, win=win) - mu_xy

    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    num = (2.0 * mu_xy + c1) * (2.0 * sig_xy + c2)
    den = (mu_x2 + mu_y2 + c1) * (sig_x2 + sig_y2 + c2)
    ssim_map = num / np.maximum(den, 1e-12)
    return round(float(np.clip(np.mean(ssim_map), -1.0, 1.0)), 6)


def _min_shifted_diff(arr_a: np.ndarray, arr_b: np.ndarray, max_shift_px: int) -> np.ndarray:
    """Compute per-pixel minimum max-channel difference across shifts in [-max_shift_px, +max_shift_px]."""
    base = np.max(np.abs(arr_a - arr_b), axis=2)
    s = max(0, min(4, int(max_shift_px)))
    if s == 0:
        return base
    h, w = base.shape
    best = base.copy()
    for dy in range(-s, s + 1):
        for dx in range(-s, s + 1):
            if dx == 0 and dy == 0:
                continue
            ay1, ay2 = max(0, -dy), min(h, h - dy)
            ax1, ax2 = max(0, -dx), min(w, w - dx)
            by1, by2 = max(0, dy), min(h, h + dy)
            bx1, bx2 = max(0, dx), min(w, w + dx)
            if ay2 <= ay1 or ax2 <= ax1:
                continue
            cand = np.max(np.abs(arr_a[ay1:ay2, ax1:ax2] - arr_b[by1:by2, bx1:bx2]), axis=2)
            best[ay1:ay2, ax1:ax2] = np.minimum(best[ay1:ay2, ax1:ax2], cand)
    return best


def compute_frame_diff_ratio(
    img_a: Image.Image,
    img_b: Image.Image,
    channel_tolerance: int = 8,
    ignore_rects: list[list[int]] | None = None,
    max_shift_px: int = 0,
) -> float:
    """Fast vectorized ratio of differing pixels in [0.0, 1.0]."""
    arr_a, arr_b, _ = _to_comparable_arrays(img_a, img_b)
    max_ch = _min_shifted_diff(arr_a, arr_b, max_shift_px=max_shift_px)
    changed = max_ch > int(channel_tolerance)
    if ignore_rects:
        h, w = changed.shape
        for r in ignore_rects:
            if len(r) == 4:
                x1, y1, x2, y2 = max(0, int(r[0])), max(0, int(r[1])), min(w, int(r[2])), min(h, int(r[3]))
                if x2 > x1 and y2 > y1:
                    changed[y1:y2, x1:x2] = False
    return float(np.mean(changed))


def _extract_changed_regions(changed_mask: np.ndarray, cell: int = 24, max_regions: int = 20) -> list[list[int]]:
    """Cluster changed pixels into coarse axis-aligned bounding boxes [x1, y1, x2, y2]."""
    h, w = changed_mask.shape
    gh = (h + cell - 1) // cell
    gw = (w + cell - 1) // cell
    grid = np.zeros((gh, gw), dtype=bool)
    for gy in range(gh):
        y1, y2 = gy * cell, min(h, (gy + 1) * cell)
        row_slice = changed_mask[y1:y2, :]
        if not np.any(row_slice):
            continue
        for gx in range(gw):
            x1, x2 = gx * cell, min(w, (gx + 1) * cell)
            if np.any(row_slice[:, x1:x2]):
                grid[gy, gx] = True

    visited = np.zeros_like(grid)
    regions: list[list[int]] = []
    for gy in range(gh):
        for gx in range(gw):
            if not grid[gy, gx] or visited[gy, gx]:
                continue
            stack = [(gy, gx)]
            visited[gy, gx] = True
            min_y = max_y = gy
            min_x = max_x = gx
            while stack:
                cy, cx = stack.pop()
                min_y = min(min_y, cy)
                max_y = max(max_y, cy)
                min_x = min(min_x, cx)
                max_x = max(max_x, cx)
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        ny, nx = cy + dy, cx + dx
                        if 0 <= ny < gh and 0 <= nx < gw and grid[ny, nx] and not visited[ny, nx]:
                            visited[ny, nx] = True
                            stack.append((ny, nx))
            regions.append(
                [
                    min_x * cell,
                    min_y * cell,
                    min(w, (max_x + 1) * cell),
                    min(h, (max_y + 1) * cell),
                ]
            )
            if len(regions) >= max_regions:
                return regions
    return regions


def detect_dynamic_rects(frames: list[Image.Image], channel_tolerance: int = 8) -> list[list[int]]:
    """Detect self-changing areas (blinking carets, clocks, spinners) across 2+ consecutive frames."""
    if len(frames) < 2:
        return []
    arr0, arr1, _ = _to_comparable_arrays(frames[0], frames[1])
    acc = np.max(np.abs(arr0 - arr1), axis=2) > int(channel_tolerance)
    for nxt in frames[2:]:
        a0, an, _ = _to_comparable_arrays(frames[0], nxt)
        if a0.shape[:2] == acc.shape:
            acc |= np.max(np.abs(a0 - an), axis=2) > int(channel_tolerance)
    return _extract_changed_regions(acc, cell=16, max_regions=25)


def compare_images(
    baseline: Image.Image | str | pathlib.Path,
    current: Image.Image | str | pathlib.Path,
    max_diff_ratio: float = 0.01,
    channel_tolerance: int = 8,
    ignore_rects: list[list[int]] | None = None,
    diff_out_path: str | pathlib.Path | None = None,
    max_shift_px: int = 0,
    min_ssim: float | None = None,
) -> dict[str, Any]:
    """Perceptual & pixel comparison: SSIM, anti-shift tolerance, ignore masks, changed regions & 3-panel PNG."""
    img_a = baseline if isinstance(baseline, Image.Image) else Image.open(baseline)
    img_b = current if isinstance(current, Image.Image) else Image.open(current)
    arr_a, arr_b, size_mismatch = _to_comparable_arrays(img_a, img_b)
    h, w, _ = arr_a.shape

    abs_diff = np.abs(arr_a - arr_b)
    max_ch = _min_shifted_diff(arr_a, arr_b, max_shift_px=max_shift_px)
    changed = max_ch > int(channel_tolerance)

    masked_pixels = 0
    if ignore_rects:
        mask = np.zeros((h, w), dtype=bool)
        for r in ignore_rects:
            if len(r) == 4:
                x1, y1, x2, y2 = max(0, int(r[0])), max(0, int(r[1])), min(w, int(r[2])), min(h, int(r[3]))
                if x2 > x1 and y2 > y1:
                    mask[y1:y2, x1:x2] = True
        changed[mask] = False
        masked_pixels = int(np.sum(mask))

    total_pixels = int(h * w)
    effective_pixels = max(1, total_pixels - masked_pixels)
    changed_pixels = int(np.sum(changed))
    diff_ratio = round(changed_pixels / effective_pixels, 6)
    mean_abs_diff = round(float(np.mean(abs_diff)), 3)
    max_abs_diff = int(np.max(abs_diff)) if total_pixels > 0 else 0
    ssim_val = compute_ssim(arr_a, arr_b, ignore_rects=ignore_rects)
    regions = _extract_changed_regions(changed)

    passed = bool(diff_ratio <= float(max_diff_ratio))
    if min_ssim is not None:
        passed = passed and (ssim_val >= float(min_ssim))

    diff_png_str = None
    if diff_out_path is not None:
        out_p = pathlib.Path(diff_out_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        cur_u8 = arr_b.astype(np.uint8)
        heat = (cur_u8.astype(np.float32) * 0.45).astype(np.uint8)
        heat[changed] = np.array([239, 68, 68], dtype=np.uint8)
        heat_img = Image.fromarray(heat, mode="RGB")
        hdraw = ImageDraw.Draw(heat_img)
        for rx1, ry1, rx2, ry2 in regions:
            hdraw.rectangle([rx1, ry1, rx2 - 1, ry2 - 1], outline=(250, 204, 21), width=2)
        if ignore_rects:
            for r in ignore_rects:
                if len(r) == 4:
                    hdraw.rectangle([r[0], r[1], r[2], r[3]], outline=(148, 163, 184), width=1)

        header_h = 24
        gap = 8
        panel_a = Image.fromarray(arr_a.astype(np.uint8), mode="RGB")
        panel_b = Image.fromarray(cur_u8, mode="RGB")
        combined = Image.new("RGB", (w * 3 + gap * 2, h + header_h), (15, 23, 42))
        cdraw = ImageDraw.Draw(combined)
        labels = [
            (0, "BASELINE"),
            (w + gap, "ATUAL"),
            ((w + gap) * 2, f"DIFF ({diff_ratio * 100:.2f}% | SSIM {ssim_val:.3f})"),
        ]
        for lx, lbl in labels:
            cdraw.text((lx + 6, 5), lbl, fill=(226, 232, 240))
        combined.paste(panel_a, (0, header_h))
        combined.paste(panel_b, (w + gap, header_h))
        combined.paste(heat_img, ((w + gap) * 2, header_h))
        combined.save(out_p)
        diff_png_str = str(out_p)

    return {
        "passed": passed,
        "diff_ratio": diff_ratio,
        "max_diff_ratio": float(max_diff_ratio),
        "ssim": ssim_val,
        "min_ssim": min_ssim,
        "max_shift_px": int(max_shift_px),
        "changed_pixels": changed_pixels,
        "total_pixels": total_pixels,
        "masked_pixels": masked_pixels,
        "mean_abs_diff": mean_abs_diff,
        "max_abs_diff": max_abs_diff,
        "size_mismatch": size_mismatch,
        "baseline_size": list(img_a.size),
        "current_size": list(img_b.size),
        "changed_regions": regions,
        "diff_png": diff_png_str,
    }


# ---------------------------------------------------------------------------
# Exact Multi-Scale & Alpha-Masked FFT Normalized Cross-Correlation (pure numpy)
# ---------------------------------------------------------------------------
def _fft_corr2d(haystack: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    hh, hw = haystack.shape
    nh, nw = kernel.shape
    fh = 1 << int(np.ceil(np.log2(hh + nh - 1)))
    fw = 1 << int(np.ceil(np.log2(hw + nw - 1)))
    corr = np.fft.irfft2(
        np.fft.rfft2(haystack, s=(fh, fw)) * np.fft.rfft2(kernel[::-1, ::-1], s=(fh, fw)),
        s=(fh, fw),
    )
    return corr[nh - 1 : hh, nw - 1 : hw]


def _fft_ncc_map(
    haystack_gray: np.ndarray,
    needle_gray: np.ndarray,
    mask: np.ndarray | None = None,
) -> np.ndarray:
    """Compute exact zero-mean (optionally alpha-masked) Normalized Cross-Correlation in O(N log N)."""
    hh, hw = haystack_gray.shape
    nh, nw = needle_gray.shape
    if nh > hh or nw > hw or nh < 2 or nw < 2:
        return np.empty((0, 0), dtype=np.float32)

    s = haystack_gray.astype(np.float64)
    t = needle_gray.astype(np.float64)

    if mask is not None and np.any(mask == 0):
        m = (mask > 0).astype(np.float64)
        n_pix = float(np.sum(m))
        if n_pix < 4:
            return np.empty((0, 0), dtype=np.float32)
        t_mean = float(np.sum(t * m) / n_pix)
        t_zero = (t - t_mean) * m
        t_norm = float(np.sqrt(np.sum(t_zero * t_zero)))
        if t_norm < 1e-6:
            return np.empty((0, 0), dtype=np.float32)
        numerator = _fft_corr2d(s, t_zero)
        win_sum = _fft_corr2d(s, m)
        win_sum2 = _fft_corr2d(s * s, m)
        win_var = np.maximum(win_sum2 - (win_sum * win_sum) / n_pix, 1e-6)
        denom = np.sqrt(win_var) * t_norm
        return np.clip(numerator / denom, -1.0, 1.0).astype(np.float32)

    t_zero = t - np.mean(t)
    t_norm = float(np.sqrt(np.sum(t_zero * t_zero)))
    if t_norm < 1e-6:
        mean_t = float(np.mean(t))
        diff = np.abs(s - mean_t)
        ii = np.pad(diff, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
        win_err = (ii[nh:, nw:] - ii[:-nh, nw:] - ii[nh:, :-nw] + ii[:-nh, :-nw]) / (nh * nw * 255.0)
        return (1.0 - win_err).astype(np.float32)

    numerator = _fft_corr2d(s, t_zero)
    ii = np.pad(s, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
    ii2 = np.pad(s * s, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
    win_sum = ii[nh:, nw:] - ii[:-nh, nw:] - ii[nh:, :-nw] + ii[:-nh, :-nw]
    win_sum2 = ii2[nh:, nw:] - ii2[:-nh, nw:] - ii2[nh:, :-nw] + ii2[:-nh, :-nw]
    n_pix = float(nh * nw)
    win_var = np.maximum(win_sum2 - (win_sum * win_sum) / n_pix, 1e-6)
    denom = np.sqrt(win_var) * t_norm
    return np.clip(numerator / denom, -1.0, 1.0).astype(np.float32)


def find_template_in_image(
    haystack: Image.Image | str | pathlib.Path,
    template: Image.Image | str | pathlib.Path,
    threshold: float = 0.85,
    max_matches: int = 5,
    multi_scale: bool = False,
    scales: list[float] | None = None,
) -> dict[str, Any]:
    """Locate a template image inside a screenshot (supports multi-scale DPI invariance and RGBA alpha masks)."""
    h_img = haystack if isinstance(haystack, Image.Image) else Image.open(haystack)
    t_img = template if isinstance(template, Image.Image) else Image.open(template)
    h_gray = np.asarray(h_img.convert("L"), dtype=np.float32)

    has_alpha = t_img.mode in ("RGBA", "LA")
    alpha_img = t_img.split()[-1] if has_alpha else None
    t_base_l = t_img.convert("L")

    scale_list = scales if scales else ([0.75, 0.85, 1.0, 1.15, 1.25, 1.5] if multi_scale else [1.0])
    all_candidates: list[dict[str, Any]] = []
    global_best = -1.0

    for sc in scale_list:
        sc_f = float(sc)
        tw = max(2, int(round(t_base_l.width * sc_f)))
        th = max(2, int(round(t_base_l.height * sc_f)))
        if tw > h_img.width or th > h_img.height:
            continue
        cur_t = t_base_l if abs(sc_f - 1.0) < 1e-3 else t_base_l.resize((tw, th), Image.Resampling.LANCZOS)
        cur_mask = None
        if alpha_img is not None:
            cur_a = alpha_img if abs(sc_f - 1.0) < 1e-3 else alpha_img.resize((tw, th), Image.Resampling.NEAREST)
            a_arr = np.asarray(cur_a, dtype=np.uint8)
            if np.any(a_arr < 128):
                cur_mask = (a_arr >= 128).astype(np.uint8)

        score_map = _fft_ncc_map(h_gray, np.asarray(cur_t, dtype=np.float32), mask=cur_mask)
        if score_map.size == 0:
            continue
        s_best = float(np.max(score_map))
        if s_best > global_best:
            global_best = s_best

        work = score_map.copy()
        for _ in range(max_matches):
            idx = int(np.argmax(work))
            y, x = divmod(idx, work.shape[1])
            score = float(work[y, x])
            if score < float(threshold):
                break
            all_candidates.append(
                {
                    "score": round(score, 4),
                    "scale": round(sc_f, 3),
                    "rel_rect": [int(x), int(y), int(x + tw), int(y + th)],
                    "center_rel": [int(x + tw // 2), int(y + th // 2)],
                }
            )
            y1, y2 = max(0, y - max(4, th // 2)), min(work.shape[0], y + max(4, th // 2))
            x1, x2 = max(0, x - max(4, tw // 2)), min(work.shape[1], x + max(4, tw // 2))
            work[y1:y2, x1:x2] = -1.0

    # Cross-scale Non-Maximum Suppression
    all_candidates.sort(key=lambda m: m["score"], reverse=True)
    final_matches: list[dict[str, Any]] = []
    for cand in all_candidates:
        cx, cy = cand["center_rel"]
        cw = cand["rel_rect"][2] - cand["rel_rect"][0]
        ch = cand["rel_rect"][3] - cand["rel_rect"][1]
        dup = False
        for kept in final_matches:
            kx, ky = kept["center_rel"]
            if abs(cx - kx) < cw * 0.5 and abs(cy - ky) < ch * 0.5:
                dup = True
                break
        if not dup:
            final_matches.append(cand)
            if len(final_matches) >= max_matches:
                break

    return {
        "found": bool(final_matches),
        "best_score": round(max(0.0, global_best), 4),
        "threshold": float(threshold),
        "alpha_masked": bool(has_alpha and alpha_img is not None and np.any(np.asarray(alpha_img) < 128)),
        "scales_tested": [round(float(s), 3) for s in scale_list],
        "template_size": [int(t_base_l.width), int(t_base_l.height)],
        "matches": final_matches,
    }


# ---------------------------------------------------------------------------
# Persistent Windows 10/11 WinRT OCR Worker (10x faster!) + Frame Hash Cache
# ---------------------------------------------------------------------------
_WINRT_OCR_WORKER_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] | Out-Null

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function AwaitOp($op, $resultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($resultType).Invoke($null, @($op))
    $netTask.Wait() | Out-Null
    return $netTask.Result
}

$engineCache = @{}
function GetEngine([string]$lang) {
    $key = if ($lang) { $lang } else { 'auto' }
    if ($engineCache.ContainsKey($key)) { return $engineCache[$key] }
    $eng = $null
    if ($key -ne 'auto') {
        $langObj = [Windows.Globalization.Language]::new($key)
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($langObj)) {
            $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langObj)
        }
    }
    if ($null -eq $eng) {
        $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    }
    if ($null -eq $eng) { throw 'Nenhum idioma OCR disponivel no Windows.' }
    $engineCache[$key] = $eng
    return $eng
}

[Console]::Out.WriteLine('{"ready":true}')
[Console]::Out.Flush()

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $line = $line.Trim()
    if (-not $line) { continue }
    try {
        $req = $line | ConvertFrom-Json
        $imgPath = [string]$req.path
        $lang = if ($req.lang) { [string]$req.lang } else { 'auto' }
        $file = AwaitOp ([Windows.Storage.StorageFile]::GetFileFromPathAsync($imgPath)) ([Windows.Storage.StorageFile])
        $stream = AwaitOp ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        try {
            $decoder = AwaitOp ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bitmap = AwaitOp ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        } finally {
            $stream.Dispose()
        }
        $engine = GetEngine $lang
        $ocrRes = AwaitOp ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $linesOut = @()
        foreach ($ln in $ocrRes.Lines) {
            $wordsOut = @()
            $minX = 999999; $minY = 999999; $maxX = 0; $maxY = 0
            foreach ($wd in $ln.Words) {
                $r = $wd.BoundingRect
                $x1 = [int][Math]::Round($r.X)
                $y1 = [int][Math]::Round($r.Y)
                $x2 = [int][Math]::Round($r.X + $r.Width)
                $y2 = [int][Math]::Round($r.Y + $r.Height)
                if ($x1 -lt $minX) { $minX = $x1 }
                if ($y1 -lt $minY) { $minY = $y1 }
                if ($x2 -gt $maxX) { $maxX = $x2 }
                if ($y2 -gt $maxY) { $maxY = $y2 }
                $wordsOut += [PSCustomObject]@{
                    text = $wd.Text
                    rect = @($x1, $y1, $x2, $y2)
                    center = @([int](($x1 + $x2) / 2), [int](($y1 + $y2) / 2))
                }
            }
            if ($wordsOut.Count -eq 0) { continue }
            $linesOut += [PSCustomObject]@{
                text = $ln.Text
                rect = @($minX, $minY, $maxX, $maxY)
                center = @([int](($minX + $maxX) / 2), [int](($minY + $maxY) / 2))
                words = $wordsOut
            }
        }
        $out = [PSCustomObject]@{
            ok = $true
            language = $engine.RecognizerLanguage.LanguageTag
            text = $ocrRes.Text
            lines = $linesOut
        }
        [Console]::Out.WriteLine(($out | ConvertTo-Json -Depth 6 -Compress))
        [Console]::Out.Flush()
    } catch {
        $errObj = [PSCustomObject]@{ ok = $false; error = $_.Exception.Message }
        [Console]::Out.WriteLine(($errObj | ConvertTo-Json -Compress))
        [Console]::Out.Flush()
    }
}
"""


def _readline_with_timeout(stream: Any, timeout_s: float) -> str:
    """Read one line from a pipe stream with a hard wall-clock timeout to avoid deadlocks."""
    q: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)

    def _reader() -> None:
        try:
            q.put((True, stream.readline()))
        except BaseException as exc:  # noqa: BLE001
            q.put((False, exc))

    t = threading.Thread(target=_reader, daemon=True, name="WgaOcrPipeRead")
    t.start()
    try:
        ok, val = q.get(timeout=max(0.1, float(timeout_s)))
    except queue.Empty as exc:
        raise TimeoutError(f"WinRT OCR worker timed out after {timeout_s:.1f}s.") from exc
    if not ok:
        raise val
    return str(val)


class _PersistentWinRtOcrWorker:
    """Thread-safe persistent PowerShell WinRT OCR worker (keeps assemblies loaded -> ~50ms per frame)."""

    def __init__(self, read_timeout_s: float = 15.0) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._script_path: pathlib.Path | None = None
        self._cache: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        self.read_timeout_s = float(read_timeout_s)

    def _ensure_started(self) -> subprocess.Popen:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self.close()
        fd, sp = tempfile.mkstemp(prefix="wga_ocr_worker_", suffix=".ps1")
        os.close(fd)
        self._script_path = pathlib.Path(sp)
        self._script_path.write_text(_WINRT_OCR_WORKER_PS, encoding="utf-8")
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
        ready_line = _readline_with_timeout(self._proc.stdout, timeout_s=max(10.0, self.read_timeout_s))
        if not ready_line or '"ready"' not in ready_line:
            err = ""
            try:
                if self._proc.stderr:
                    err = self._proc.stderr.read()
            except Exception:  # noqa: BLE001
                pass
            self.close()
            raise RuntimeError(f"WinRT OCR worker failed to start: {err.strip() or ready_line!r}")
        return self._proc

    def recognize_file(self, img_path: pathlib.Path, lang: str = "auto", cache_key: str | None = None) -> dict[str, Any]:
        with self._lock:
            if cache_key is not None:
                ck = (cache_key, lang)
                if ck in self._cache:
                    self._cache.move_to_end(ck)
                    return json.loads(json.dumps(self._cache[ck]))

            for attempt in range(2):
                proc = self._ensure_started()
                assert proc.stdin is not None and proc.stdout is not None
                try:
                    proc.stdin.write(json.dumps({"path": str(img_path), "lang": lang}) + "\n")
                    proc.stdin.flush()
                    raw = _readline_with_timeout(proc.stdout, timeout_s=self.read_timeout_s)
                    if not raw:
                        raise BrokenPipeError("OCR worker closed stdout")
                    data = json.loads(raw)
                    if not data.get("ok", True):
                        raise RuntimeError(f"Windows WinRT OCR error: {data.get('error')}")
                    lines = data.get("lines") or []
                    if isinstance(lines, dict):
                        lines = [lines]
                    for ln in lines:
                        wds = ln.get("words") or []
                        if isinstance(wds, dict):
                            ln["words"] = [wds]
                    result = {
                        "language": data.get("language", lang),
                        "text": data.get("text", ""),
                        "lines": lines,
                    }
                    if cache_key is not None:
                        ck = (cache_key, lang)
                        self._cache[ck] = result
                        if len(self._cache) > 32:
                            self._cache.popitem(last=False)
                    return json.loads(json.dumps(result))
                except (BrokenPipeError, OSError, TimeoutError, json.JSONDecodeError):
                    self.close()
                    if attempt == 1:
                        raise
            raise RuntimeError("OCR worker failed unexpectedly.")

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


_OCR_WORKER = _PersistentWinRtOcrWorker()
atexit.register(_OCR_WORKER.close)


def shutdown_ocr_worker() -> None:
    _OCR_WORKER.close()


def _image_fast_hash(img: Image.Image) -> str:
    thumb = img.convert("L").resize((128, 128), Image.Resampling.BILINEAR)
    return hashlib.sha1(thumb.tobytes() + f"{img.width}x{img.height}".encode()).hexdigest()


def run_windows_ocr(
    image: Image.Image | str | pathlib.Path,
    lang: str = "auto",
    use_cache: bool = True,
) -> dict[str, Any]:
    """Run persistent built-in Windows 10/11 WinRT OCR (~50ms warm) with bounding boxes."""
    tmp_file: pathlib.Path | None = None
    cache_key: str | None = None
    if isinstance(image, Image.Image):
        if use_cache:
            cache_key = _image_fast_hash(image)
        fd, p = tempfile.mkstemp(prefix="wga_ocr_", suffix=".png")
        os.close(fd)
        tmp_file = pathlib.Path(p)
        image.convert("RGB").save(tmp_file)
        img_path = tmp_file
    else:
        img_path = pathlib.Path(image).resolve()
        if not img_path.is_file():
            raise FileNotFoundError(f"Imagem para OCR nao encontrada: {img_path}")
        if use_cache:
            st = img_path.stat()
            cache_key = f"{img_path}:{st.st_size}:{st.st_mtime_ns}"

    try:
        return _OCR_WORKER.recognize_file(img_path, lang=str(lang or "auto"), cache_key=cache_key)
    finally:
        if tmp_file is not None:
            tmp_file.unlink(missing_ok=True)


def find_text_in_ocr(ocr_result: dict[str, Any], query: str) -> list[dict[str, Any]]:
    """Find all matching words or multi-word spans in OCR output, returning bounding boxes & centers."""
    needle = norm_label(query)
    if not needle:
        return []
    matches: list[dict[str, Any]] = []
    for ln in ocr_result.get("lines", []):
        ln_text = str(ln.get("text", ""))
        words = ln.get("words", [])
        for wd in words:
            wt = norm_label(str(wd.get("text", "")))
            if wt == needle or needle in wt:
                matches.append(
                    {
                        "match_type": "word_exact" if wt == needle else "word_substr",
                        "text": wd["text"],
                        "rel_rect": wd["rect"],
                        "center_rel": wd["center"],
                    }
                )
        if " " in needle and words:
            tokens = needle.split()
            n_tok = len(tokens)
            for i in range(0, len(words) - n_tok + 1):
                span = words[i : i + n_tok]
                joined = " ".join(norm_label(str(w.get("text", ""))) for w in span)
                if joined == needle or needle in joined:
                    x1 = min(int(w["rect"][0]) for w in span)
                    y1 = min(int(w["rect"][1]) for w in span)
                    x2 = max(int(w["rect"][2]) for w in span)
                    y2 = max(int(w["rect"][3]) for w in span)
                    matches.append(
                        {
                            "match_type": "phrase",
                            "text": " ".join(str(w.get("text", "")) for w in span),
                            "rel_rect": [x1, y1, x2, y2],
                            "center_rel": [(x1 + x2) // 2, (y1 + y2) // 2],
                        }
                    )
        if not matches and needle in norm_label(ln_text):
            matches.append(
                {
                    "match_type": "line",
                    "text": ln_text,
                    "rel_rect": ln["rect"],
                    "center_rel": ln["center"],
                }
            )
    return matches


# ---------------------------------------------------------------------------
# Token-Efficient State Delta & Compact Element Summary
# ---------------------------------------------------------------------------
def _el_key(el: dict[str, Any]) -> str:
    hwnd = int(el.get("hwnd") or 0)
    if hwnd:
        return f"h:{hwnd}"
    aid = el.get("automation_id") or ""
    if aid:
        return f"a:{aid}:{el.get('control_type', '')}"
    r = el.get("rel_rect") or [0, 0, 0, 0]
    return f"p:{el.get('control_type', '')}:{r[0] // 8}:{r[1] // 8}:{r[2] // 8}:{r[3] // 8}"


def format_compact_elements(elements: list[dict[str, Any]]) -> list[str]:
    """One-line token-efficient element list for AI agents."""
    out: list[str] = []
    for el in elements:
        ref = el.get("ref", "?")
        ct = (el.get("control_type") or el.get("cls") or "Control").replace("Control", "")
        nm = (el.get("name") or el.get("text") or "").replace("\n", " ").strip()[:48]
        r = el.get("rel_rect") or [0, 0, 0, 0]
        src = " [ocr]" if el.get("name_source") == "ocr" else ""
        dis = " [disabled]" if el.get("enabled") is False else ""
        out.append(f"[{ref}] {ct} {nm!r}{src}{dis} ({r[0]},{r[1]},{r[2]},{r[3]})")
    return out


def compute_state_delta(
    prev_elements: list[dict[str, Any]],
    cur_elements: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute added, removed, and text/enabled-changed controls between two inspections."""
    prev_map = {_el_key(e): e for e in prev_elements}
    cur_map = {_el_key(e): e for e in cur_elements}

    added = [format_compact_elements([cur_map[k]])[0] for k in cur_map if k not in prev_map]
    removed = [format_compact_elements([prev_map[k]])[0] for k in prev_map if k not in cur_map]
    changed: list[dict[str, Any]] = []
    for k, cur in cur_map.items():
        old = prev_map.get(k)
        if not old:
            continue
        old_txt = old.get("text") or old.get("name") or ""
        cur_txt = cur.get("text") or cur.get("name") or ""
        if old_txt != cur_txt or old.get("enabled") != cur.get("enabled"):
            changed.append(
                {
                    "ref": cur.get("ref"),
                    "control_type": cur.get("control_type"),
                    "old_text": old_txt,
                    "new_text": cur_txt,
                    "old_enabled": old.get("enabled"),
                    "new_enabled": cur.get("enabled"),
                }
            )
    return {
        "has_changes": bool(added or removed or changed),
        "added_count": len(added),
        "removed_count": len(removed),
        "changed_count": len(changed),
        "added": added[:30],
        "removed": removed[:30],
        "changed": changed[:30],
    }
