# -*- coding: utf-8 -*-
"""Persistent Windows 10/11 WinRT OCR worker (~50ms warm) with LRU cache and wall-clock read timeout."""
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

from PIL import Image

from win_gui_agent.errors import ActionTimeoutError
from win_gui_agent.logging_config import get_logger
from win_gui_agent.win32_backend import norm_label

_log = get_logger("vision_ocr")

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
        raise ActionTimeoutError(f"WinRT OCR worker timed out after {timeout_s:.1f}s.") from exc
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
                except (BrokenPipeError, OSError, TimeoutError, json.JSONDecodeError) as exc:
                    _log.warning("ocr_worker_retry", extra={"data": {"attempt": attempt + 1, "error": str(exc)}})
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
    return hashlib.sha256(thumb.tobytes() + f"{img.width}x{img.height}".encode()).hexdigest()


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
