# -*- coding: utf-8 -*-
"""Tests for Issue #8: GPU/WGC capture fallback cascade and OCR worker automatic restart on broken pipe/timeout."""
from __future__ import annotations

import json
import pathlib
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

from win_gui_agent import capture_wgc, win32_backend
from win_gui_agent.vision_ocr import _PersistentWinRtOcrWorker


class CaptureCascadeAndWorkerRecoveryTests(unittest.TestCase):
    def test_capture_window_gpu_cascades_wgc_to_mss_to_none(self) -> None:
        img_wgc = Image.new("RGB", (64, 48), (10, 20, 30))
        img_mss = Image.new("RGB", (64, 48), (40, 50, 60))

        with patch.object(capture_wgc._GPU_WORKER, "capture_hwnd", return_value=("wgc_d3d11", img_wgc)):
            strat, img = capture_wgc.capture_window_gpu(123, (0, 0, 64, 48))
            self.assertEqual(strat, "wgc_d3d11")
            self.assertIs(img, img_wgc)

        with (
            patch.object(capture_wgc._GPU_WORKER, "capture_hwnd", return_value=("none", None)),
            patch("win_gui_agent.capture_wgc.capture_window_mss", return_value=img_mss),
        ):
            strat, img = capture_wgc.capture_window_gpu(123, (0, 0, 64, 48))
            self.assertEqual(strat, "mss_gpu")
            self.assertIs(img, img_mss)

        with (
            patch.object(capture_wgc._GPU_WORKER, "capture_hwnd", return_value=("none", None)),
            patch("win_gui_agent.capture_wgc.capture_window_mss", return_value=None),
        ):
            strat, img = capture_wgc.capture_window_gpu(123, (0, 0, 64, 48))
            self.assertEqual(strat, "none")
            self.assertIsNone(img)

    def test_capture_window_image_prefer_gpu_uses_gpu_first(self) -> None:
        non_solid = Image.new("RGB", (100, 80), (20, 40, 60))
        non_solid.putpixel((50, 40), (220, 220, 220))
        with (
            patch("win_gui_agent.win32_backend.get_rect", return_value=(0, 0, 100, 80)),
            patch("win_gui_agent.win32_backend.get_visual_rect", return_value=(0, 0, 100, 80)),
            patch("win_gui_agent.capture_wgc.capture_window_gpu", return_value=("wgc_d3d11", non_solid)),
        ):
            ok, strat, img = win32_backend.capture_window_image(123, prefer_gpu=True)
            self.assertTrue(ok)
            self.assertEqual(strat, "wgc_d3d11")
            self.assertEqual(img.size, (100, 80))

    def test_ocr_worker_recovers_after_broken_pipe_on_first_attempt(self) -> None:
        worker = _PersistentWinRtOcrWorker(read_timeout_s=2.0)
        p1 = MagicMock()
        p1.stdin = MagicMock()
        p1.stdout = MagicMock()
        p1.stderr = MagicMock()
        p1.poll.return_value = None

        p2 = MagicMock()
        p2.stdin = MagicMock()
        p2.stdout = MagicMock()
        p2.stderr = MagicMock()
        p2.poll.return_value = None

        good_json = json.dumps({"ok": True, "language": "en-US", "text": "Recovered", "lines": []}) + "\n"
        with tempfile.TemporaryDirectory() as td:
            img_p = pathlib.Path(td) / "t.png"
            Image.new("RGB", (40, 20), (255, 255, 255)).save(img_p)

            with (
                patch.object(worker, "_ensure_started", side_effect=[p1, p2]),
                patch("win_gui_agent.vision_ocr._readline_with_timeout", side_effect=[BrokenPipeError("boom"), good_json]),
            ):
                res = worker.recognize_file(img_p, lang="auto", cache_key="k1")
                self.assertEqual(res["text"], "Recovered")
                # Cached second call hits LRU cache without spawning worker
                res2 = worker.recognize_file(img_p, lang="auto", cache_key="k1")
                self.assertEqual(res2["text"], "Recovered")


if __name__ == "__main__":
    unittest.main()
