"""On-demand FFmpeg H.264/AAC transcoder with VAAPI probe, libx264 fallback, and LRU disk cache."""
from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

_probe_lock = threading.Lock()
_vaapi_supported: bool | None = None
_transcode_locks: dict[str, threading.Lock] = {}
_transcode_locks_guard = threading.Lock()


def _get_lock(key: str) -> threading.Lock:
    with _transcode_locks_guard:
        if key not in _transcode_locks:
            _transcode_locks[key] = threading.Lock()
        return _transcode_locks[key]


def detect_vaapi_available() -> bool:
    """Probe /dev/dri/renderD128 with ffmpeg h264_vaapi once and cache the result."""
    global _vaapi_supported
    with _probe_lock:
        if _vaapi_supported is not None:
            return _vaapi_supported
        device = Path("/dev/dri/renderD128")
        if not device.exists():
            _vaapi_supported = False
            return False
        try:
            proc = subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-y",
                    "-v",
                    "error",
                    "-vaapi_device",
                    str(device),
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=128x128:d=0.1",
                    "-vf",
                    "format=nv12,hwupload",
                    "-c:v",
                    "h264_vaapi",
                    "-f",
                    "null",
                    "-",
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=8,
            )
            _vaapi_supported = proc.returncode == 0
        except Exception:
            _vaapi_supported = False
        return _vaapi_supported


def enforce_transcode_cache_lru(cache_dir: Path, max_gb: float) -> None:
    """Delete least-recently-accessed cached MP4s if cache exceeds max_gb."""
    if not cache_dir.exists():
        return
    max_bytes = int(max(0.2, max_gb) * (1024 ** 3))
    files: list[tuple[float, int, Path]] = []
    total = 0
    for p in cache_dir.glob("*.mp4"):
        try:
            st = p.stat()
            total += st.st_size
            files.append((st.st_mtime, st.st_size, p))
        except OSError:
            pass
    if total <= max_bytes:
        return
    files.sort(key=lambda x: x[0])  # oldest first
    for _, sz, p in files:
        if total <= max_bytes:
            break
        try:
            p.unlink(missing_ok=True)
            total -= sz
        except OSError:
            pass


def ensure_transcoded_mp4(
    src_path: Path,
    data_dir: Path,
    fingerprint: str,
    max_cache_gb: float = 5.0,
) -> Path:
    """Return path to cached browser-safe H.264/AAC MP4, transcoding synchronously if needed."""
    cache_dir = data_dir / "transcode_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    out_path = cache_dir / f"{fingerprint}.mp4"

    if out_path.exists() and out_path.stat().st_size > 0:
        try:
            os.utime(out_path, None)
        except OSError:
            pass
        return out_path

    lock = _get_lock(fingerprint)
    with lock:
        if out_path.exists() and out_path.stat().st_size > 0:
            return out_path

        enforce_transcode_cache_lru(cache_dir, max_cache_gb)
        tmp_path = cache_dir / f"{fingerprint}.{os.getpid()}.tmp.mp4"

        def _run_libx264() -> None:
            cmd = [
                "ffmpeg",
                "-nostdin",
                "-y",
                "-v",
                "error",
                "-i",
                str(src_path),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "22",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-movflags",
                "+faststart",
                str(tmp_path),
            ]
            subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL, capture_output=True, timeout=1800)

        if detect_vaapi_available():
            cmd_vaapi = [
                "ffmpeg",
                "-nostdin",
                "-y",
                "-v",
                "error",
                "-vaapi_device",
                "/dev/dri/renderD128",
                "-i",
                str(src_path),
                "-vf",
                "format=nv12,hwupload",
                "-c:v",
                "h264_vaapi",
                "-qp",
                "23",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-movflags",
                "+faststart",
                str(tmp_path),
            ]
            res = subprocess.run(cmd_vaapi, stdin=subprocess.DEVNULL, capture_output=True, timeout=1800)
            if res.returncode != 0 or not tmp_path.exists() or tmp_path.stat().st_size == 0:
                tmp_path.unlink(missing_ok=True)
                _run_libx264()
        else:
            _run_libx264()

        tmp_path.replace(out_path)
        return out_path
