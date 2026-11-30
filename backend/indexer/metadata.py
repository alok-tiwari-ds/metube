"""Media MIME detection, EXIF extraction, FFprobe video probing, and Motion Photo pairing."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import ExifTags, Image, ImageOps
import pillow_heif

pillow_heif.register_heif_opener()

MOTION_COMPANION_EXTS = {".mp", ".cover", ".mp~2"}
BROWSER_NATIVE_IMAGE_MIMES = {"image/jpeg", "image/png", "image/gif", "image/webp", "image/avif"}
BROWSER_NATIVE_VIDEO_CODECS = {"h264", "avc1", "vp8", "vp9", "av1"}
BROWSER_NATIVE_AUDIO_CODECS = {"aac", "mp3", "opus", "vorbis", "flac", None, ""}
BROWSER_NATIVE_CONTAINERS = {"mp4", "mov", "webm", "m4v"}


def detect_real_mime(file_path: Path) -> str:
    """Inspect magic bytes first so JPEG-in-.DNG and MP4-in-.MP/.COVER are detected accurately."""
    ext = file_path.suffix.lower()
    try:
        with open(file_path, "rb") as fh:
            head = fh.read(32)
    except OSError:
        head = b""

    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1"):
            return "image/heic"
        if brand in (b"avif", b"avis"):
            return "image/avif"
        if ext in (".mov",):
            return "video/quicktime"
        return "video/mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm" if ext == ".webm" else "video/x-matroska"
    if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return "video/x-msvideo"
    if head.startswith(b"II*\x00") or head.startswith(b"MM\x00*"):
        return "image/x-adobe-dng" if ext == ".dng" else "image/tiff"

    fallback = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".jfif": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".heic": "image/heic",
        ".heif": "image/heif",
        ".dng": "image/x-adobe-dng",
        ".mp4": "video/mp4",
        ".m4v": "video/mp4",
        ".mov": "video/quicktime",
        ".webm": "video/webm",
        ".avi": "video/x-msvideo",
        ".mkv": "video/x-matroska",
        ".3gp": "video/3gpp",
        ".mts": "video/mp2t",
        ".mpg": "video/mpeg",
        ".mpeg": "video/mpeg",
        ".mp": "video/mp4",
        ".cover": "video/mp4",
        ".mp~2": "video/mp4",
    }
    return fallback.get(ext, "application/octet-stream")


def _dms_to_deg(dms: Any, ref: str | None) -> float | None:
    try:
        d = float(dms[0])
        m = float(dms[1])
        s = float(dms[2])
        deg = d + m / 60.0 + s / 3600.0
        if ref in ("S", "W", b"S", b"W"):
            deg = -deg
        return deg
    except Exception:
        return None


def _parse_exif_dt(dt_str: Any) -> int | None:
    if not isinstance(dt_str, str):
        return None
    s = dt_str.strip().rstrip("\x00")
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M:%S%z"):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            continue
    return None


def extract_photo_metadata(file_path: Path) -> dict[str, Any]:
    """Extract dimensions, camera EXIF, GPS, and embedded timestamp from an image."""
    result: dict[str, Any] = {
        "width": None,
        "height": None,
        "embedded_ts": None,
        "camera_make": None,
        "camera_model": None,
        "lat": None,
        "lng": None,
    }
    try:
        with Image.open(file_path) as img:
            exif = img.getexif()
            # Effective display dimensions respecting EXIF orientation
            oriented = ImageOps.exif_transpose(img)
            result["width"], result["height"] = oriented.size
            if oriented is not img:
                oriented.close()

            if exif:
                tag_map = {ExifTags.TAGS.get(k, k): v for k, v in exif.items()}
                make = tag_map.get("Make")
                model = tag_map.get("Model")
                if isinstance(make, str) and make.strip():
                    result["camera_make"] = make.strip().rstrip("\x00")
                if isinstance(model, str) and model.strip():
                    result["camera_model"] = model.strip().rstrip("\x00")

                # SubIFD Exif
                try:
                    exif_ifd = exif.get_ifd(0x8769)
                    if exif_ifd:
                        for k, v in exif_ifd.items():
                            name = ExifTags.TAGS.get(k, k)
                            tag_map.setdefault(name, v)
                except Exception:
                    pass

                for dt_key in ("DateTimeOriginal", "DateTimeDigitized", "DateTime"):
                    ts = _parse_exif_dt(tag_map.get(dt_key))
                    if ts:
                        result["embedded_ts"] = ts
                        break

                # GPS IFD
                try:
                    gps_ifd = exif.get_ifd(0x8825)
                    if gps_ifd:
                        gps_map = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_ifd.items()}
                        lat = _dms_to_deg(gps_map.get("GPSLatitude"), gps_map.get("GPSLatitudeRef"))
                        lng = _dms_to_deg(gps_map.get("GPSLongitude"), gps_map.get("GPSLongitudeRef"))
                        if lat is not None and lng is not None and (abs(lat) > 1e-6 or abs(lng) > 1e-6):
                            result["lat"] = lat
                            result["lng"] = lng
                except Exception:
                    pass
    except Exception:
        pass
    return result


def extract_video_metadata(file_path: Path) -> dict[str, Any]:
    """Run ffprobe to inspect video dimensions, duration, codecs, rotation, and browser playability."""
    result: dict[str, Any] = {
        "width": None,
        "height": None,
        "duration_ms": None,
        "fps": None,
        "video_codec": None,
        "audio_codec": None,
        "bitrate": None,
        "rotation": 0,
        "embedded_ts": None,
        "browser_playable": 0,
    }
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(file_path),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0 or not proc.stdout:
            return result
        data = json.loads(proc.stdout)
    except Exception:
        return result

    fmt = data.get("format") or {}
    streams = data.get("streams") or []

    try:
        if fmt.get("duration"):
            result["duration_ms"] = max(0, int(float(fmt["duration"]) * 1000))
    except (TypeError, ValueError):
        pass
    try:
        if fmt.get("bit_rate"):
            result["bitrate"] = int(fmt["bit_rate"])
    except (TypeError, ValueError):
        pass

    fmt_tags = fmt.get("tags") or {}
    ct = fmt_tags.get("creation_time")
    if isinstance(ct, str):
        try:
            dt = datetime.fromisoformat(ct.replace("Z", "+00:00"))
            result["embedded_ts"] = int(dt.timestamp())
        except ValueError:
            pass

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if v_stream:
        v_codec = str(v_stream.get("codec_name") or "").lower()
        result["video_codec"] = v_codec or None
        w = v_stream.get("width")
        h = v_stream.get("height")
        rot = 0
        # Check side_data_list or tags.rotate
        for sd in v_stream.get("side_data_list") or []:
            if "rotation" in sd:
                try:
                    rot = int(sd["rotation"])
                except (TypeError, ValueError):
                    pass
        if rot == 0 and (v_stream.get("tags") or {}).get("rotate"):
            try:
                rot = int(v_stream["tags"]["rotate"])
            except (TypeError, ValueError):
                pass
        result["rotation"] = rot
        if w and h:
            if abs(rot) in (90, 270):
                result["width"], result["height"] = int(h), int(w)
            else:
                result["width"], result["height"] = int(w), int(h)
        # Parse avg_frame_rate like "30000/1001"
        afr = v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate")
        if isinstance(afr, str) and "/" in afr:
            try:
                num, den = afr.split("/", 1)
                d = float(den)
                if d > 0:
                    result["fps"] = round(float(num) / d, 2)
            except ValueError:
                pass
        if result["duration_ms"] is None and v_stream.get("duration"):
            try:
                result["duration_ms"] = max(0, int(float(v_stream["duration"]) * 1000))
            except ValueError:
                pass

    if a_stream:
        result["audio_codec"] = str(a_stream.get("codec_name") or "").lower() or None

    ext = file_path.suffix.lower().lstrip(".")
    v_ok = (result["video_codec"] or "") in BROWSER_NATIVE_VIDEO_CODECS
    a_ok = (result["audio_codec"] or "") in BROWSER_NATIVE_AUDIO_CODECS
    c_ok = ext in BROWSER_NATIVE_CONTAINERS or ext in ("mp", "cover", "mp~2")
    # Note: mov with h264/aac plays in Chrome/Firefox/Safari via video/mp4 or video/quicktime,
    # whereas avi/mkv/3gp/mts/hevc must transcode.
    result["browser_playable"] = 1 if (v_ok and a_ok and c_ok) else 0
    return result


def motion_photo_stem(filename: str) -> str:
    """Normalize stem for pairing Pixel Motion Photos and Apple Live Photos.

    Examples:
      PXL_20230101_120000.MP.jpg -> pxl_20230101_120000
      PXL_20230101_120000.MP     -> pxl_20230101_120000
      PXL_20230202_090000.RAW-01.MP.COVER.jpg -> pxl_20230202_090000.raw-01
      PXL_20230202_090000.RAW-01.MP.COVER     -> pxl_20230202_090000.raw-01
      IMG_1234.HEIC / IMG_1234.MOV -> img_1234
    """
    low = filename.lower()
    for suf in (
        ".mp.cover.jpg",
        ".mp.cover.jpeg",
        ".mp.cover",
        ".mp.jpg",
        ".mp.jpeg",
        ".mp~2.jpg",
        ".mp~2",
        ".mp",
        ".cover",
    ):
        if low.endswith(suf):
            return low[: -len(suf)]
    return Path(low).stem
