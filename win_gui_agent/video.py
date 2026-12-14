# -*- coding: utf-8 -*-
"""Session animated GIF / optional MP4-WebM video recorder (zero mandatory external binaries)."""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import threading
import time
from typing import Any, Callable

from PIL import Image

from win_gui_agent.vision import compute_frame_diff_ratio


def build_gif_from_shots(
    shot_paths: list[str | pathlib.Path],
    out_path: str | pathlib.Path,
    frame_ms: int = 850,
    max_width: int = 960,
) -> pathlib.Path | None:
    """Compile a list of PNG screenshots into a crisp, size-optimized animated GIF."""
    frames: list[Image.Image] = []
    for sp in shot_paths:
        p = pathlib.Path(sp)
        if not p.is_file():
            continue
        with Image.open(p) as im:
            rgb = im.convert("RGB")
            if max_width > 0 and rgb.width > max_width:
                nh = max(1, int(round(rgb.height * (max_width / float(rgb.width)))))
                rgb = rgb.resize((max_width, nh), Image.Resampling.LANCZOS)
            frames.append(rgb)
    if not frames:
        return None

    # Normalize canvas size to max dimensions so Pillow GIF encoder never clips resizing frames
    mw = max(f.width for f in frames)
    mh = max(f.height for f in frames)
    normalized: list[Image.Image] = []
    for f in frames:
        if f.size == (mw, mh):
            normalized.append(f)
        else:
            bg = Image.new("RGB", (mw, mh), (15, 23, 42))
            bg.paste(f, (0, 0))
            normalized.append(bg)

    out_p = pathlib.Path(out_path).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    normalized[0].save(
        out_p,
        save_all=True,
        append_images=normalized[1:],
        duration=max(100, int(frame_ms)),
        loop=0,
        optimize=True,
    )
    return out_p


class SessionVideoRecorder:
    """Lightweight continuous session frame recorder exporting optimized animated GIF (and MP4 if ffmpeg exists)."""

    def __init__(
        self,
        capture_fn: Callable[[], Image.Image | None],
        out_dir: str | pathlib.Path,
        fps: float = 3.0,
        max_frames: int = 240,
        max_width: int = 960,
    ) -> None:
        self._capture_fn = capture_fn
        self.out_dir = pathlib.Path(out_dir).resolve()
        self.fps = max(0.5, min(12.0, float(fps)))
        self.max_frames = max(5, int(max_frames))
        self.max_width = int(max_width)
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._frames: list[Image.Image] = []
        self._durations_ms: list[int] = []
        self._lock = threading.Lock()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="WinGuiVideoRec")
        self._thread.start()

    def _loop(self) -> None:
        interval = 1.0 / self.fps
        step_ms = int(round(interval * 1000))
        while not self._stop_evt.is_set():
            t0 = time.perf_counter()
            try:
                img = self._capture_fn()
                if img is not None:
                    rgb = img.convert("RGB")
                    if self.max_width > 0 and rgb.width > self.max_width:
                        nh = max(1, int(round(rgb.height * (self.max_width / float(rgb.width)))))
                        rgb = rgb.resize((self.max_width, nh), Image.Resampling.LANCZOS)
                    with self._lock:
                        if self._frames and compute_frame_diff_ratio(self._frames[-1], rgb, channel_tolerance=12) < 0.001:
                            # Deduplicate static frames by extending duration of last frame
                            self._durations_ms[-1] = min(4000, self._durations_ms[-1] + step_ms)
                        elif len(self._frames) < self.max_frames:
                            self._frames.append(rgb)
                            self._durations_ms.append(step_ms)
            except Exception:  # noqa: BLE001
                pass
            elapsed = time.perf_counter() - t0
            self._stop_evt.wait(max(0.05, interval - elapsed))

    def stop_and_save(self, filename: str = "session.gif") -> dict[str, Any]:
        self._stop_evt.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

        with self._lock:
            frames = list(self._frames)
            durations = list(self._durations_ms)
            self._frames.clear()
            self._durations_ms.clear()

        if not frames:
            return {"saved": False, "frame_count": 0, "gif_path": None}

        mw = max(f.width for f in frames)
        mh = max(f.height for f in frames)
        norm: list[Image.Image] = []
        for f in frames:
            if f.size == (mw, mh):
                norm.append(f)
            else:
                bg = Image.new("RGB", (mw, mh), (15, 23, 42))
                bg.paste(f, (0, 0))
                norm.append(bg)

        gif_path = (self.out_dir / filename).resolve()
        gif_path.parent.mkdir(parents=True, exist_ok=True)
        norm[0].save(
            gif_path,
            save_all=True,
            append_images=norm[1:],
            duration=durations,
            loop=0,
            optimize=True,
        )

        mp4_path = None
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg and gif_path.is_file():
            cand = gif_path.with_suffix(".mp4")
            r = subprocess.run(
                [ffmpeg, "-y", "-i", str(gif_path), "-movflags", "faststart", "-pix_fmt", "yuv420p", str(cand)],
                capture_output=True,
                timeout=30,
            )
            if r.returncode == 0 and cand.is_file():
                mp4_path = str(cand)

        return {
            "saved": True,
            "frame_count": len(norm),
            "gif_path": str(gif_path),
            "mp4_path": mp4_path,
        }
