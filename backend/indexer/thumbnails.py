"""WebP thumbnail, preview (HEIC/DNG), video poster, and YouTube seekbar sprite-sheet generator."""
from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image, ImageFile, ImageOps
import pillow_heif

ImageFile.LOAD_TRUNCATED_IMAGES = True
pillow_heif.register_heif_opener()

THUMB_HEIGHT = 400
PREVIEW_MAX_DIM = 2048
SPRITE_FRAME_W = 160
SPRITE_FRAME_H = 90
SPRITE_MAX_FRAMES = 48
SPRITE_COLS = 8


def thumb_path(data_dir: Path, media_id: int) -> Path:
    bucket = f"{media_id // 1000:04d}"
    return data_dir / "thumbs" / bucket / f"{media_id}.webp"


def preview_path(data_dir: Path, media_id: int) -> Path:
    bucket = f"{media_id // 1000:04d}"
    return data_dir / "previews" / bucket / f"{media_id}.webp"


def sprite_webp_path(data_dir: Path, media_id: int) -> Path:
    bucket = f"{media_id // 1000:04d}"
    return data_dir / "sprites" / bucket / f"{media_id}.webp"


def sprite_json_path(data_dir: Path, media_id: int) -> Path:
    bucket = f"{media_id // 1000:04d}"
    return data_dir / "sprites" / bucket / f"{media_id}.json"


def face_crop_path(data_dir: Path, face_id: int) -> Path:
    bucket = f"{face_id // 1000:04d}"
    return data_dir / "faces" / bucket / f"{face_id}.webp"


def _extract_largest_embedded_jpeg(src_path: Path) -> Image.Image | None:
    """Fallback for true RAW files (DNG/CR2/NEF): extract largest embedded JPEG preview."""
    try:
        data = src_path.read_bytes()
    except OSError:
        return None
    best_img: Image.Image | None = None
    best_area = 0
    pos = 0
    import io
    while True:
        start = data.find(b"\xff\xd8\xff", pos)
        if start == -1:
            break
        end = data.find(b"\xff\xd9", start + 3)
        if end == -1:
            break
        if end - start > 10_000:
            try:
                cand = Image.open(io.BytesIO(data[start : end + 2]))
                cand.load()
                area = cand.size[0] * cand.size[1]
                if area > best_area:
                    if best_img is not None:
                        best_img.close()
                    best_img = cand
                    best_area = area
                else:
                    cand.close()
            except Exception:
                pass
        pos = start + 3
    return best_img


def _open_image_best(src_path: Path, draft_size: tuple[int, int] | None = None) -> Image.Image:
    """Open standard image, HEIC, or DNG (JPEG-in-DNG or TIFF-DNG)."""
    img: Image.Image | None = None
    try:
        img = Image.open(src_path)
        if draft_size is not None and img.format == "JPEG":
            img.draft("RGB", draft_size)
        img = ImageOps.exif_transpose(img)
        if src_path.suffix.lower() in (".dng", ".cr2", ".nef") and min(img.size) < 400:
            emb = _extract_largest_embedded_jpeg(src_path)
            if emb is not None and emb.size[0] * emb.size[1] > img.size[0] * img.size[1]:
                img.close()
                img = ImageOps.exif_transpose(emb)
    except Exception:
        img = _extract_largest_embedded_jpeg(src_path)
        if img is None:
            raise
        img = ImageOps.exif_transpose(img)

    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    elif img.mode == "RGBA":
        bg = Image.new("RGB", img.size, (0, 0, 0))
        bg.paste(img, mask=img.split()[3])
        img = bg
    return img


def generate_photo_thumb_and_preview(
    src_path: Path,
    data_dir: Path,
    media_id: int,
    needs_preview: bool = False,
) -> Path:
    """Generate 400px-tall WebP thumbnail (and optional 2048px WebP preview for HEIC/DNG)."""
    t_path = thumb_path(data_dir, media_id)
    p_path = preview_path(data_dir, media_id)

    if t_path.exists() and (not needs_preview or p_path.exists()):
        return t_path

    t_path.parent.mkdir(parents=True, exist_ok=True)
    draft_target = None if needs_preview else (1200, 1200)
    with _open_image_best(src_path, draft_size=draft_target) as img:
        w, h = img.size
        if not t_path.exists():
            scale = THUMB_HEIGHT / max(1, h)
            new_w = max(1, int(round(w * scale)))
            new_h = max(1, THUMB_HEIGHT)
            # Cap extreme panoramas so thumbnail stays reasonable
            if new_w > 1200:
                new_w = 1200
                new_h = max(1, int(round(h * (1200 / max(1, w)))))
            thumb = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
            tmp_t = t_path.with_suffix(".tmp.webp")
            thumb.save(tmp_t, format="WEBP", quality=80, method=2)
            tmp_t.replace(t_path)

        if needs_preview and not p_path.exists():
            p_path.parent.mkdir(parents=True, exist_ok=True)
            prev = img.copy()
            prev.thumbnail((PREVIEW_MAX_DIM, PREVIEW_MAX_DIM), Image.Resampling.LANCZOS)
            tmp_p = p_path.with_suffix(".tmp.webp")
            prev.save(tmp_p, format="WEBP", quality=88, method=2)
            tmp_p.replace(p_path)

    return t_path


def generate_video_poster(
    src_path: Path,
    data_dir: Path,
    media_id: int,
    duration_ms: int | None = None,
) -> Path:
    """Extract a representative 16:9-contained WebP poster frame for a video."""
    t_path = thumb_path(data_dir, media_id)
    if t_path.exists():
        return t_path

    t_path.parent.mkdir(parents=True, exist_ok=True)
    seek_sec = 0.0
    if duration_ms and duration_ms > 2000:
        seek_sec = min(10.0, (duration_ms / 1000.0) * 0.15)

    tmp_t = t_path.with_suffix(".tmp.webp")

    def _poster_cmd(ss: str) -> list[str]:
        return [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-threads",
            "2",
            "-ss",
            ss,
            "-noaccurate_seek",
            "-i",
            str(src_path),
            "-frames:v",
            "1",
            "-vf",
            "scale='min(640,iw)':-2",
            "-c:v",
            "libwebp",
            "-quality",
            "82",
            str(tmp_t),
        ]

    res = subprocess.run(_poster_cmd(f"{seek_sec:.2f}"), stdin=subprocess.DEVNULL, capture_output=True, timeout=25)
    if res.returncode != 0 or not tmp_t.exists() or tmp_t.stat().st_size == 0:
        subprocess.run(_poster_cmd("0"), check=True, stdin=subprocess.DEVNULL, capture_output=True, timeout=25)
    tmp_t.replace(t_path)
    return t_path


def generate_video_sprite(
    src_path: Path,
    data_dir: Path,
    media_id: int,
    duration_ms: int | None,
) -> tuple[Path, Path]:
    """Generate a YouTube-style WebP seekbar sprite sheet + JSON timestamp metadata.

    Branch A (<= 300 MB): single-pass FFmpeg with -skip_frame nokey (keyframe-only decode).
    Branch B (> 300 MB): fast input keyframe seeking across 16 evenly spaced timestamps.
    """
    s_webp = sprite_webp_path(data_dir, media_id)
    s_json = sprite_json_path(data_dir, media_id)
    if s_webp.exists() and s_json.exists():
        return s_webp, s_json

    s_webp.parent.mkdir(parents=True, exist_ok=True)
    dur_sec = max(1.0, (duration_ms or 1000) / 1000.0)
    file_size = src_path.stat().st_size if src_path.exists() else 0
    tmp_webp = s_webp.with_suffix(".tmp.webp")

    used_single_pass = False
    if file_size <= 300 * 1024 * 1024:
        count = min(24, max(4, int(math.ceil(dur_sec / 3.0))))
        if dur_sec < 4.0:
            count = max(2, int(math.ceil(dur_sec)))
        fps_val = count / dur_sec
        rows = max(1, int(math.ceil(count / SPRITE_COLS)))
        vf = (
            f"fps={fps_val:.5f},"
            f"scale={SPRITE_FRAME_W}:{SPRITE_FRAME_H}:force_original_aspect_ratio=decrease,"
            f"pad={SPRITE_FRAME_W}:{SPRITE_FRAME_H}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"tile={SPRITE_COLS}x{rows}"
        )

        def _run_pass(skip_nokey: bool) -> subprocess.CompletedProcess | None:
            cmd = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-threads", "2"]
            if skip_nokey:
                cmd.extend(["-skip_frame", "nokey"])
            cmd.extend([
                "-i", str(src_path),
                "-vf", vf,
                "-frames:v", "1",
                "-c:v", "libwebp",
                "-quality", "72",
                str(tmp_webp),
            ])
            try:
                return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
            except subprocess.TimeoutExpired:
                tmp_webp.unlink(missing_ok=True)
                return None

        res = _run_pass(skip_nokey=True)
        if res is None or res.returncode != 0 or not tmp_webp.exists() or tmp_webp.stat().st_size == 0:
            tmp_webp.unlink(missing_ok=True)
            res = _run_pass(skip_nokey=False)

        if res is not None and res.returncode == 0 and tmp_webp.exists() and tmp_webp.stat().st_size > 0:
            tmp_webp.replace(s_webp)
            step_ms = int((dur_sec * 1000.0) / count)
            timestamps_ms = [min(int(dur_sec * 1000), i * step_ms) for i in range(count)]
            used_single_pass = True
        else:
            tmp_webp.unlink(missing_ok=True)

    if not used_single_pass:
        count = min(16, max(6, int(math.ceil(dur_sec / 8.0))))
        rows = max(1, int(math.ceil(count / SPRITE_COLS)))
        span = max(0.5, dur_sec - 0.5)
        seek_times = [min(span, 0.25 + (i * span) / max(1, count)) for i in range(count)]

        sheet = Image.new("RGB", (SPRITE_COLS * SPRITE_FRAME_W, rows * SPRITE_FRAME_H), (0, 0, 0))
        frame_bytes = SPRITE_FRAME_W * SPRITE_FRAME_H * 3
        extracted_ts: list[int] = []
        vf = (
            f"scale={SPRITE_FRAME_W}:{SPRITE_FRAME_H}:force_original_aspect_ratio=decrease,"
            f"pad={SPRITE_FRAME_W}:{SPRITE_FRAME_H}:(ow-iw)/2:(oh-ih)/2:color=black"
        )
        for i, t_sec in enumerate(seek_times):
            cmd = [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-threads",
                "2",
                "-ss",
                f"{t_sec:.2f}",
                "-noaccurate_seek",
                "-i",
                str(src_path),
                "-frames:v",
                "1",
                "-vf",
                vf,
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ]
            try:
                res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
            except subprocess.TimeoutExpired:
                continue
            if res.returncode == 0 and len(res.stdout) >= frame_bytes:
                tile = Image.frombytes("RGB", (SPRITE_FRAME_W, SPRITE_FRAME_H), res.stdout[:frame_bytes])
                col = len(extracted_ts) % SPRITE_COLS
                row = len(extracted_ts) // SPRITE_COLS
                sheet.paste(tile, (col * SPRITE_FRAME_W, row * SPRITE_FRAME_H))
                extracted_ts.append(int(t_sec * 1000))

        if not extracted_ts:
            raise RuntimeError(f"Failed to seek-extract any sprite frames from {src_path}")

        actual_count = len(extracted_ts)
        actual_rows = max(1, int(math.ceil(actual_count / SPRITE_COLS)))
        if actual_rows < rows:
            sheet = sheet.crop((0, 0, SPRITE_COLS * SPRITE_FRAME_W, actual_rows * SPRITE_FRAME_H))
        sheet.save(tmp_webp, format="WEBP", quality=72, method=2)
        tmp_webp.replace(s_webp)
        count = actual_count
        rows = actual_rows
        timestamps_ms = extracted_ts

    meta: dict[str, Any] = {
        "media_id": media_id,
        "cols": SPRITE_COLS,
        "rows": rows,
        "frame_w": SPRITE_FRAME_W,
        "frame_h": SPRITE_FRAME_H,
        "count": count,
        "duration_ms": int(dur_sec * 1000),
        "timestamps_ms": timestamps_ms,
    }
    tmp_json = s_json.with_suffix(".tmp.json")
    tmp_json.write_text(json.dumps(meta), encoding="utf-8")
    tmp_json.replace(s_json)
    return s_webp, s_json
