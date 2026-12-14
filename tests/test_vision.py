# -*- coding: utf-8 -*-
"""Tests for visual engine: SoM annotation, grid, visual diff, FFT template matching, and WinRT OCR."""
from __future__ import annotations

import pathlib
import tempfile
import unittest

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from win_gui_agent.vision import (
    compare_images,
    compute_frame_diff_ratio,
    find_template_in_image,
    find_text_in_ocr,
    render_annotated_image,
    run_windows_ocr,
)


class VisionEngineTests(unittest.TestCase):
    def test_som_annotation_and_grid_renders_distinct_image(self) -> None:
        base = Image.new("RGB", (400, 300), (240, 244, 248))
        elements = [
            {"ref": 1, "control_type": "ButtonControl", "cls": "Button", "rel_rect": [20, 40, 120, 75]},
            {"ref": 2, "control_type": "EditControl", "cls": "Edit", "rel_rect": [20, 90, 260, 120]},
            {"ref": 3, "control_type": "CheckBoxControl", "cls": "Button", "rel_rect": [20, 140, 150, 165]},
        ]
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "som.png"
            annotated = render_annotated_image(base, elements, show_grid=True, grid_step=100, out_path=out)
            self.assertTrue(out.is_file())
            self.assertEqual(annotated.size, (400, 300))
            self.assertGreater(compute_frame_diff_ratio(base, annotated), 0.01)

    def test_compare_images_detects_change_and_respects_ignore_rects(self) -> None:
        img_a = Image.new("RGB", (200, 160), (20, 30, 40))
        img_b = img_a.copy()
        draw = ImageDraw.Draw(img_b)
        draw.rectangle([120, 80, 180, 130], fill=(230, 50, 50))

        with tempfile.TemporaryDirectory() as td:
            diff_png = pathlib.Path(td) / "diff.png"
            res = compare_images(img_a, img_b, max_diff_ratio=0.01, diff_out_path=diff_png)
            self.assertFalse(res["passed"])
            self.assertGreater(res["diff_ratio"], 0.05)
            self.assertTrue(res["changed_regions"])
            self.assertTrue(diff_png.is_file())

            # Masking the modified rectangle makes visual comparison pass
            res_masked = compare_images(img_a, img_b, max_diff_ratio=0.001, ignore_rects=[[118, 78, 182, 132]])
            self.assertTrue(res_masked["passed"])
            self.assertEqual(res_masked["changed_pixels"], 0)

    def test_fft_template_matching_locates_exact_coordinates(self) -> None:
        rng = np.random.default_rng(42)
        hay_arr = rng.integers(30, 90, size=(220, 320, 3), dtype=np.uint8)
        # Create a high-contrast 32x28 icon template and embed it at (x=173, y=91)
        tpl = Image.new("RGB", (32, 28), (20, 20, 20))
        tdraw = ImageDraw.Draw(tpl)
        tdraw.rectangle([3, 3, 28, 24], outline=(255, 255, 255), width=2)
        tdraw.ellipse([8, 6, 23, 21], fill=(240, 180, 40))
        tdraw.line([(4, 24), (28, 4)], fill=(50, 220, 255), width=2)

        hay = Image.fromarray(hay_arr, mode="RGB")
        hay.paste(tpl, (173, 91))

        res = find_template_in_image(hay, tpl, threshold=0.92)
        self.assertTrue(res["found"])
        self.assertGreater(res["best_score"], 0.98)
        rect = res["matches"][0]["rel_rect"]
        self.assertEqual(rect[:2], [173, 91])

    def test_find_text_in_ocr_matches_word_and_phrase(self) -> None:
        mock_ocr = {
            "language": "pt-BR",
            "text": "Confirmar Pedido\nTotal R$ 150,00",
            "lines": [
                {
                    "text": "Confirmar Pedido",
                    "rect": [10, 10, 150, 30],
                    "center": [80, 20],
                    "words": [
                        {"text": "Confirmar", "rect": [10, 10, 85, 30], "center": [47, 20]},
                        {"text": "Pedido", "rect": [90, 10, 150, 30], "center": [120, 20]},
                    ],
                }
            ],
        }
        m_word = find_text_in_ocr(mock_ocr, "Confirmar")
        self.assertTrue(m_word)
        self.assertEqual(m_word[0]["center_rel"], [47, 20])
        m_phrase = find_text_in_ocr(mock_ocr, "Confirmar Pedido")
        self.assertTrue(m_phrase)
        self.assertEqual(m_phrase[0]["rel_rect"], [10, 10, 150, 30])

    def test_native_windows_winrt_ocr_reads_rendered_text(self) -> None:
        img = Image.new("RGB", (480, 120), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arial.ttf", 36)
        except Exception:  # noqa: BLE001
            font = ImageFont.load_default()
        draw.text((30, 35), "SALVAR REGISTRO", fill=(0, 0, 0), font=font)
        res = run_windows_ocr(img, lang="auto")
        self.assertIn("SALVAR", res.get("text", "").upper())
        matches = find_text_in_ocr(res, "SALVAR")
        self.assertTrue(matches)


if __name__ == "__main__":
    unittest.main()
