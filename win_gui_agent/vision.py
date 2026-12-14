# -*- coding: utf-8 -*-
"""Visual engine: Set-of-Mark annotation, grid overlay, visual diff, FFT template matching, and Windows WinRT OCR."""
from __future__ import annotations

import json
import pathlib
import subprocess
import tempfile
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from win_gui_agent.win32_backend import norm_label


# ---------------------------------------------------------------------------
# Color palette by element category for Set-of-Mark (SoM)
# ---------------------------------------------------------------------------
_CATEGORY_COLORS: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    # category -> (outline_rgb, badge_fill_rgb)
    "action": ((14, 165, 233), (2, 132, 199)),     # Button, MenuItem, Hyperlink
    "input": ((16, 185, 129), (5, 150, 105)),      # Edit, Document, ComboBox
    "toggle": ((245, 158, 11), (217, 119, 6)),     # CheckBox, Radio, TabItem, Slider
    "item": ((168, 85, 247), (126, 34, 206)),      # ListItem, TreeItem, DataItem
    "other": ((244, 63, 94), (190, 18, 60)),       # Fallback / custom control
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
        # Try placing badge at top-left above box, then inside top-left, then top-right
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
# Visual Diff, Change Detection & Regression Comparison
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


def compute_frame_diff_ratio(
    img_a: Image.Image,
    img_b: Image.Image,
    channel_tolerance: int = 8,
    ignore_rects: list[list[int]] | None = None,
) -> float:
    """Fast vectorized ratio of differing pixels in [0.0, 1.0]."""
    arr_a, arr_b, _ = _to_comparable_arrays(img_a, img_b)
    diff = np.abs(arr_a - arr_b)
    changed = np.max(diff, axis=2) > int(channel_tolerance)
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


def compare_images(
    baseline: Image.Image | str | pathlib.Path,
    current: Image.Image | str | pathlib.Path,
    max_diff_ratio: float = 0.01,
    channel_tolerance: int = 8,
    ignore_rects: list[list[int]] | None = None,
    diff_out_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Compare baseline and current images, returning metrics, changed regions, and optional 3-panel diff PNG."""
    img_a = baseline if isinstance(baseline, Image.Image) else Image.open(baseline)
    img_b = current if isinstance(current, Image.Image) else Image.open(current)
    arr_a, arr_b, size_mismatch = _to_comparable_arrays(img_a, img_b)
    h, w, _ = arr_a.shape

    abs_diff = np.abs(arr_a - arr_b)
    max_ch = np.max(abs_diff, axis=2)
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
    regions = _extract_changed_regions(changed)

    diff_png_str = None
    if diff_out_path is not None:
        out_p = pathlib.Path(diff_out_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        # Build highlighted diff panel (dimmed current + bright red changed pixels + yellow boxes)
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
            ((w + gap) * 2, f"DIFF ({diff_ratio * 100:.2f}% | {len(regions)} regioes)"),
        ]
        for lx, lbl in labels:
            cdraw.text((lx + 6, 5), lbl, fill=(226, 232, 240))
        combined.paste(panel_a, (0, header_h))
        combined.paste(panel_b, (w + gap, header_h))
        combined.paste(heat_img, ((w + gap) * 2, header_h))
        combined.save(out_p)
        diff_png_str = str(out_p)

    return {
        "passed": bool(diff_ratio <= float(max_diff_ratio)),
        "diff_ratio": diff_ratio,
        "max_diff_ratio": float(max_diff_ratio),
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
# Exact FFT Normalized Cross-Correlation (Template Matching, pure numpy)
# ---------------------------------------------------------------------------
def _fft_ncc_map(haystack_gray: np.ndarray, needle_gray: np.ndarray) -> np.ndarray:
    """Compute exact zero-mean Normalized Cross-Correlation map in O(N log N) via 2D FFT + integral image."""
    hh, hw = haystack_gray.shape
    nh, nw = needle_gray.shape
    if nh > hh or nw > hw or nh < 2 or nw < 2:
        return np.empty((0, 0), dtype=np.float32)

    t = needle_gray.astype(np.float64)
    t_zero = t - np.mean(t)
    t_norm = float(np.sqrt(np.sum(t_zero * t_zero)))
    if t_norm < 1e-6:
        # Constant-color template fallback: compare normalized absolute difference
        s = haystack_gray.astype(np.float64)
        mean_t = float(np.mean(t))
        diff = np.abs(s - mean_t)
        ii = np.pad(diff, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
        win_err = (ii[nh:, nw:] - ii[:-nh, nw:] - ii[nh:, :-nw] + ii[:-nh, :-nw]) / (nh * nw * 255.0)
        return (1.0 - win_err).astype(np.float32)

    s = haystack_gray.astype(np.float64)
    # Cross-correlation via FFT (flip template for correlation)
    fh = 1 << int(np.ceil(np.log2(hh + nh - 1)))
    fw = 1 << int(np.ceil(np.log2(hw + nw - 1)))
    corr_full = np.fft.irfft2(
        np.fft.rfft2(s, s=(fh, fw)) * np.fft.rfft2(t_zero[::-1, ::-1], s=(fh, fw)),
        s=(fh, fw),
    )
    valid_h = hh - nh + 1
    valid_w = hw - nw + 1
    numerator = corr_full[nh - 1 : nh - 1 + valid_h, nw - 1 : nw - 1 + valid_w]

    # Local mean & variance via summed-area tables
    ii = np.pad(s, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
    ii2 = np.pad(s * s, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
    win_sum = ii[nh:, nw:] - ii[:-nh, nw:] - ii[nh:, :-nw] + ii[:-nh, :-nw]
    win_sum2 = ii2[nh:, nw:] - ii2[:-nh, nw:] - ii2[nh:, :-nw] + ii2[:-nh, :-nw]
    n_pix = float(nh * nw)
    win_var = np.maximum(win_sum2 - (win_sum * win_sum) / n_pix, 1e-6)
    denom = np.sqrt(win_var) * t_norm
    ncc = np.clip(numerator / denom, -1.0, 1.0)
    return ncc.astype(np.float32)


def find_template_in_image(
    haystack: Image.Image | str | pathlib.Path,
    template: Image.Image | str | pathlib.Path,
    threshold: float = 0.85,
    max_matches: int = 5,
) -> dict[str, Any]:
    """Locate a template image inside a screenshot using fast FFT Normalized Cross-Correlation."""
    h_img = haystack if isinstance(haystack, Image.Image) else Image.open(haystack)
    t_img = template if isinstance(template, Image.Image) else Image.open(template)
    h_gray = np.asarray(h_img.convert("L"), dtype=np.float32)
    t_gray = np.asarray(t_img.convert("L"), dtype=np.float32)
    nh, nw = t_gray.shape

    score_map = _fft_ncc_map(h_gray, t_gray)
    if score_map.size == 0:
        return {"found": False, "best_score": 0.0, "threshold": threshold, "matches": []}

    best_score = float(np.max(score_map))
    work = score_map.copy()
    matches: list[dict[str, Any]] = []
    for _ in range(max_matches):
        idx = int(np.argmax(work))
        y, x = divmod(idx, work.shape[1])
        sc = float(work[y, x])
        if sc < float(threshold):
            break
        matches.append(
            {
                "score": round(sc, 4),
                "rel_rect": [int(x), int(y), int(x + nw), int(y + nh)],
                "center_rel": [int(x + nw // 2), int(y + nh // 2)],
            }
        )
        # Non-maximum suppression around found match
        y1 = max(0, y - max(4, nh // 2))
        y2 = min(work.shape[0], y + max(4, nh // 2))
        x1 = max(0, x - max(4, nw // 2))
        x2 = min(work.shape[1], x + max(4, nw // 2))
        work[y1:y2, x1:x2] = -1.0

    return {
        "found": bool(matches),
        "best_score": round(best_score, 4),
        "threshold": float(threshold),
        "template_size": [int(nw), int(nh)],
        "matches": matches,
    }


# ---------------------------------------------------------------------------
# Native Windows 10/11 WinRT OCR (zero external binaries!)
# ---------------------------------------------------------------------------
_WINRT_OCR_PS = r"""
param([string]$ImagePath, [string]$Lang)
$ErrorActionPreference = 'Stop'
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

$file = AwaitOp ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream = AwaitOp ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = AwaitOp ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = AwaitOp ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

$engine = $null
if ($Lang -and $Lang -ne 'auto') {
    $langObj = [Windows.Globalization.Language]::new($Lang)
    if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($langObj)) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langObj)
    }
}
if ($null -eq $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if ($null -eq $engine) {
    throw 'Nenhum idioma OCR disponivel no Windows.'
}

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
    language = $engine.RecognizerLanguage.LanguageTag
    text = $ocrRes.Text
    lines = $linesOut
}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$out | ConvertTo-Json -Depth 6 -Compress
"""


def run_windows_ocr(
    image: Image.Image | str | pathlib.Path,
    lang: str = "auto",
    timeout_s: int = 20,
) -> dict[str, Any]:
    """Run built-in Windows 10/11 WinRT OCR and return text + word/line bounding boxes."""
    tmp_file: pathlib.Path | None = None
    if isinstance(image, Image.Image):
        fd, p = tempfile.mkstemp(prefix="wga_ocr_", suffix=".png")
        import os

        os.close(fd)
        tmp_file = pathlib.Path(p)
        image.convert("RGB").save(tmp_file)
        img_path = tmp_file
    else:
        img_path = pathlib.Path(image).resolve()
        if not img_path.is_file():
            raise FileNotFoundError(f"Imagem para OCR nao encontrada: {img_path}")

    script_fd, script_p = tempfile.mkstemp(prefix="wga_ocr_", suffix=".ps1")
    import os

    os.close(script_fd)
    script_path = pathlib.Path(script_p)
    try:
        script_path.write_text(_WINRT_OCR_PS, encoding="utf-8")
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script_path),
                "-ImagePath",
                str(img_path),
                "-Lang",
                str(lang or "auto"),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Windows WinRT OCR falhou (rc={proc.returncode}): {proc.stderr.strip()}")
        raw = proc.stdout.strip()
        if not raw:
            return {"language": lang, "text": "", "lines": []}
        data = json.loads(raw)
        # ConvertTo-Json turns 1-element arrays into single dicts in PS 5.1; normalize to list!
        lines = data.get("lines") or []
        if isinstance(lines, dict):
            lines = [lines]
        for ln in lines:
            wds = ln.get("words") or []
            if isinstance(wds, dict):
                ln["words"] = [wds]
        data["lines"] = lines
        return data
    finally:
        script_path.unlink(missing_ok=True)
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
        # Try exact/substring match on individual words first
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
        # Try contiguous multi-word span inside the line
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
        # Fallback: whole line substring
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
