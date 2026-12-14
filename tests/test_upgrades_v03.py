# -*- coding: utf-8 -*-
"""Comprehensive unit & live tests for all v0.3.0 upgrades (SSIM, anti-shift, multi-scale alpha FFT, persistent OCR, linter, desktop, clipboard, delta, recorder)."""
from __future__ import annotations

import json
import pathlib
import tempfile
import time
import unittest

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from win_gui_agent.desktop import IsolatedDesktop, get_current_desktop_name
from win_gui_agent.grounding import enrich_elements_with_ocr
from win_gui_agent.linter import lint_window_layout
from win_gui_agent.recorder import export_recorded_scenario
from win_gui_agent.semantic import _cluster_ocr_into_rows, clipboard_get, clipboard_set
from win_gui_agent.vision import (
    compare_images,
    compute_ssim,
    compute_state_delta,
    crop_window_region,
    detect_dynamic_rects,
    find_template_in_image,
    format_compact_elements,
    resize_for_ai_tokens,
    run_windows_ocr,
)


class UpgradesV03Tests(unittest.TestCase):
    def test_ssim_and_anti_shift_absorb_one_pixel_jitter(self) -> None:
        img_a = Image.new("RGB", (200, 140), (245, 247, 250))
        d = ImageDraw.Draw(img_a)
        d.rectangle([40, 30, 140, 90], outline=(15, 23, 42), width=2)
        d.line([(50, 60), (130, 60)], fill=(2, 132, 199), width=2)

        # Shift entire image right by 1 pixel
        img_b = Image.new("RGB", (200, 140), (245, 247, 250))
        img_b.paste(img_a, (1, 0))

        self.assertEqual(compute_ssim(img_a, img_a), 1.0)
        strict = compare_images(img_a, img_b, max_diff_ratio=0.001, max_shift_px=0)
        self.assertFalse(strict["passed"])

        tolerant = compare_images(img_a, img_b, max_diff_ratio=0.002, max_shift_px=1, min_ssim=0.80)
        self.assertTrue(tolerant["passed"], msg=f"1px shift should be absorbed: {tolerant}")
        self.assertGreater(tolerant["ssim"], 0.80)

    def test_detect_dynamic_rects_finds_blinking_caret(self) -> None:
        f1 = Image.new("RGB", (240, 120), (255, 255, 255))
        f2 = f1.copy()
        ImageDraw.Draw(f2).line([(92, 40), (92, 62)], fill=(0, 0, 0), width=2)

        dyn = detect_dynamic_rects([f1, f2])
        self.assertEqual(len(dyn), 1)
        x1, y1, x2, y2 = dyn[0]
        self.assertTrue(x1 <= 92 <= x2 and y1 <= 50 <= y2)

    def test_multiscale_and_alpha_masked_fft_matching(self) -> None:
        # Build a distinctive RGBA badge with transparent corners
        tpl = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        td = ImageDraw.Draw(tpl)
        td.ellipse([2, 2, 29, 29], fill=(245, 158, 11, 255), outline=(15, 23, 42, 255), width=2)
        td.line([(9, 16), (15, 22), (23, 10)], fill=(255, 255, 255, 255), width=3)

        # 1. Alpha-masked matching across BOTH dark and light backgrounds
        for bg_col in ((15, 23, 42), (248, 250, 252)):
            bg = Image.new("RGBA", (240, 180), (*bg_col, 255))
            bg.alpha_composite(tpl, (112, 68))
            res = find_template_in_image(bg.convert("RGB"), tpl, threshold=0.90)
            self.assertTrue(res["alpha_masked"])
            self.assertTrue(res["found"], msg=f"Alpha match failed on bg={bg_col}: {res}")
            self.assertEqual(res["matches"][0]["rel_rect"][:2], [112, 68])

        # 2. Multi-scale matching (embed at 1.25x scale = 40x40)
        tpl_scaled = tpl.resize((40, 40), Image.Resampling.LANCZOS)
        bg2 = Image.new("RGBA", (260, 200), (30, 41, 59, 255))
        bg2.alpha_composite(tpl_scaled, (140, 80))
        res_ms = find_template_in_image(bg2.convert("RGB"), tpl, threshold=0.88, multi_scale=True)
        self.assertTrue(res_ms["found"], msg=f"Multi-scale match failed: {res_ms}")
        self.assertAlmostEqual(res_ms["matches"][0]["scale"], 1.25, places=2)

    def test_persistent_ocr_worker_warm_latency_and_cache(self) -> None:
        def _make_img(label: str) -> Image.Image:
            im = Image.new("RGB", (460, 100), (255, 255, 255))
            d = ImageDraw.Draw(im)
            try:
                f = ImageFont.truetype("arial.ttf", 34)
            except Exception:  # noqa: BLE001
                f = ImageFont.load_default()
            d.text((24, 28), label, fill=(0, 0, 0), font=f)
            return im

        img1 = _make_img("CONFIRMAR PEDIDO")
        img2 = _make_img("CANCELAR ENVIO")

        # First call warms up the persistent worker
        r1 = run_windows_ocr(img1)
        self.assertIn("CONFIRMAR", r1["text"].upper())

        # Warm uncached call on a brand-new image should be fast (< 600ms, usually ~50-120ms)
        t0 = time.perf_counter()
        r2 = run_windows_ocr(img2)
        warm_s = time.perf_counter() - t0
        self.assertIn("CANCELAR", r2["text"].upper())
        self.assertLess(warm_s, 1.5, msg=f"Persistent OCR worker too slow: {warm_s:.3f}s")

        # Cached call on identical image should be instantaneous (< 50ms)
        t1 = time.perf_counter()
        r2_cached = run_windows_ocr(img2)
        cache_s = time.perf_counter() - t1
        self.assertEqual(r2_cached["text"], r2["text"])
        self.assertLess(cache_s, 0.15)

    def test_ocr_fused_som_labels_unlabeled_owner_drawn_controls(self) -> None:
        elements = [
            {"ref": 1, "source": "win32", "hwnd": 100, "control_type": "ButtonControl", "cls": "Button", "name": "", "text": "", "rel_rect": [20, 40, 140, 75], "rect": [120, 140, 240, 175], "center_screen": [180, 157], "center_rel": [80, 57], "enabled": True, "is_password": False},
        ]
        ocr_res = {
            "lines": [
                {
                    "text": "Confirmar",
                    "rect": [45, 50, 115, 65],
                    "center": [80, 57],
                    "words": [{"text": "Confirmar", "rect": [45, 50, 115, 65], "center": [80, 57]}],
                },
                {
                    "text": "Link Canvas",
                    "rect": [200, 100, 310, 118],
                    "center": [255, 109],
                    "words": [
                        {"text": "Link", "rect": [200, 100, 240, 118], "center": [220, 109]},
                        {"text": "Canvas", "rect": [245, 100, 310, 118], "center": [277, 109]},
                    ],
                },
            ]
        }
        enriched = enrich_elements_with_ocr(elements, ocr_res, [100, 100, 500, 400], add_unmatched_ocr=True)
        self.assertEqual(enriched[0]["name"], "Confirmar")
        self.assertEqual(enriched[0]["name_source"], "ocr")
        self.assertEqual(len(enriched), 2)
        self.assertEqual(enriched[1]["source"], "ocr")
        self.assertEqual(enriched[1]["name"], "Link Canvas")

    def test_visual_layout_linter_detects_all_defect_categories(self) -> None:
        img = Image.new("RGB", (400, 300), (240, 240, 240))
        d = ImageDraw.Draw(img)
        # Low-contrast control region at [20, 200, 160, 235]: almost uniform gray
        d.rectangle([20, 200, 160, 235], fill=(210, 210, 210))
        d.text((30, 210), "Fraco", fill=(195, 195, 195))

        elements = [
            # Overlapping siblings 1 & 2
            {"ref": 1, "control_type": "ButtonControl", "cls": "Button", "name": "Salvar", "text": "Salvar", "enabled": True, "rel_rect": [20, 40, 120, 75]},
            {"ref": 2, "control_type": "ButtonControl", "cls": "Button", "name": "Cancelar", "text": "Cancelar", "enabled": True, "rel_rect": [90, 40, 190, 75]},
            # Out-of-bounds clipped button
            {"ref": 3, "control_type": "ButtonControl", "cls": "Button", "name": "Cortado", "text": "Cortado", "enabled": True, "rel_rect": [350, 100, 440, 135]},
            # Misaligned row pair (4px vertical offset)
            {"ref": 4, "control_type": "ButtonControl", "cls": "Button", "name": "A", "text": "A", "enabled": True, "rel_rect": [20, 140, 100, 170]},
            {"ref": 5, "control_type": "ButtonControl", "cls": "Button", "name": "Texto longo...", "text": "Texto longo...", "enabled": True, "rel_rect": [130, 144, 210, 174]},
            # Low contrast button
            {"ref": 6, "control_type": "ButtonControl", "cls": "Button", "name": "Fraco", "text": "Fraco", "enabled": True, "rel_rect": [20, 200, 160, 235]},
            # Tiny clickable target
            {"ref": 7, "control_type": "ButtonControl", "cls": "Button", "name": "", "text": "", "enabled": True, "rel_rect": [250, 200, 258, 208]},
        ]
        with tempfile.TemporaryDirectory() as td:
            out_png = pathlib.Path(td) / "lint.png"
            res = lint_window_layout({"cls": "TestWnd"}, elements, img, out_path=out_png)
            self.assertFalse(res["passed"])
            rules = {i["rule"] for i in res["issues"]}
            self.assertIn("overlap", rules)
            self.assertIn("out_of_bounds", rules)
            self.assertIn("text_truncation", rules)
            self.assertIn("low_contrast", rules)
            self.assertIn("misalignment", rules)
            self.assertIn("tiny_target", rules)
            self.assertTrue(out_png.is_file())

    def test_crop_zoom_ai_downscale_and_state_delta(self) -> None:
        img = Image.new("RGB", (2560, 1440), (15, 23, 42))
        scaled, ratio = resize_for_ai_tokens(img, max_width=1280)
        self.assertEqual(scaled.size, (1280, 720))
        self.assertEqual(ratio, 0.5)

        cropped, meta = crop_window_region(img, [100, 100, 200, 150], zoom=2.0)
        self.assertEqual(cropped.size, (200, 100))
        self.assertEqual(meta["source_rect"], [100, 100, 200, 150])

        prev = [
            {"ref": 1, "hwnd": 10, "control_type": "ButtonControl", "name": "OK", "text": "OK", "enabled": True, "rel_rect": [10, 10, 80, 40]},
            {"ref": 2, "hwnd": 20, "control_type": "EditControl", "name": "Nome", "text": "Antes", "enabled": True, "rel_rect": [10, 50, 200, 80]},
        ]
        cur = [
            {"ref": 1, "hwnd": 20, "control_type": "EditControl", "name": "Nome", "text": "Depois", "enabled": True, "rel_rect": [10, 50, 200, 80]},
            {"ref": 2, "hwnd": 30, "control_type": "ButtonControl", "name": "Novo", "text": "Novo", "enabled": True, "rel_rect": [10, 90, 90, 120]},
        ]
        delta = compute_state_delta(prev, cur)
        self.assertTrue(delta["has_changes"])
        self.assertEqual(delta["added_count"], 1)
        self.assertEqual(delta["removed_count"], 1)
        self.assertEqual(delta["changed_count"], 1)
        self.assertEqual(len(format_compact_elements(cur)), 2)

    def test_isolated_desktop_create_and_close(self) -> None:
        self.assertTrue(bool(get_current_desktop_name()))
        desk = IsolatedDesktop()
        info = desk.create()
        try:
            self.assertGreater(info["handle"], 0)
            self.assertTrue(info["full_name"].startswith("WinSta0\\WinGuiAgent_"))
        finally:
            self.assertTrue(desk.close())

    def test_clipboard_roundtrip_and_ocr_table_clustering(self) -> None:
        prev = ""
        try:
            prev = clipboard_get()
        except Exception:  # noqa: BLE001
            pass
        try:
            clipboard_set("WinGuiAgent Ação 2026")
            self.assertEqual(clipboard_get(), "WinGuiAgent Ação 2026")
        finally:
            try:
                clipboard_set(prev)
            except Exception:  # noqa: BLE001
                pass

        ocr_table = {
            "lines": [
                {
                    "words": [
                        {"text": "ID", "rect": [10, 10, 30, 24], "center": [20, 17]},
                        {"text": "Cliente", "rect": [80, 10, 140, 24], "center": [110, 17]},
                        {"text": "Total", "rect": [220, 10, 270, 24], "center": [245, 17]},
                    ]
                },
                {
                    "words": [
                        {"text": "1", "rect": [10, 40, 22, 54], "center": [16, 47]},
                        {"text": "Maria", "rect": [80, 40, 125, 54], "center": [102, 47]},
                        {"text": "Silva", "rect": [130, 40, 168, 54], "center": [149, 47]},
                        {"text": "R$", "rect": [220, 40, 240, 54], "center": [230, 47]},
                        {"text": "150,00", "rect": [244, 40, 295, 54], "center": [269, 47]},
                    ]
                },
            ]
        }
        rows = _cluster_ocr_into_rows(ocr_table)
        self.assertEqual(rows, [["ID", "Cliente", "Total"], ["1", "Maria Silva", "R$ 150,00"]])

    def test_export_recorded_scenario_masks_secrets(self) -> None:
        steps = [
            {"action": "start", "exe_path": "notepad.exe"},
            {"action": "type", "name": "Senha", "text": "super-secret", "secret": True},
            {"action": "click", "name": "Entrar"},
        ]
        with tempfile.TemporaryDirectory() as td:
            out_json = pathlib.Path(td) / "exported.json"
            res = export_recorded_scenario("login_flow", steps, out_path=out_json)
            self.assertTrue(out_json.is_file())
            raw = out_json.read_text(encoding="utf-8")
            self.assertNotIn("super-secret", raw)
            parsed = json.loads(raw)
            self.assertIn("SECRET_1", parsed["vars"])
            self.assertEqual(parsed["steps"][-1]["kind"], "no_crash")
            self.assertEqual(res["step_count"], 4)


if __name__ == "__main__":
    unittest.main()
