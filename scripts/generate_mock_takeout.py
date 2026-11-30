"""Generate a realistic synthetic Google Photos Takeout fixture (extracted + zip) for dev & tests."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw
import pillow_heif

pillow_heif.register_heif_opener()


def _make_image(path: Path, size: tuple[int, int], color: tuple[int, int, int], label: str, fmt: str = "JPEG") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, size[0] - 20, size[1] - 20], outline=(255, 255, 255), width=4)
    draw.text((40, 40), label, fill=(255, 255, 255))
    img.save(path, format=fmt)


def _make_video(path: Path, duration_sec: float, width: int, height: int, codec: str = "libx264", color: str = "blue") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={duration_sec}:size={width}x{height}:rate=24",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_sec}",
        "-c:v",
        codec,
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
    ]
    if path.suffix.lower() in (".mp", ".cover", ".mp~2"):
        cmd.extend(["-f", "mp4"])
    cmd.append(str(path))
    subprocess.run(cmd, check=True)


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def generate_mock_takeout(dest_root: Path, include_zip: bool = True) -> dict[str, Path]:
    """Create extracted Takeout under dest_root/extracted/Takeout/Google Photos and optional zip."""
    extracted_base = dest_root / "extracted"
    gp = extracted_base / "Takeout" / "Google Photos"
    if extracted_base.exists():
        shutil.rmtree(extracted_base)
    gp.mkdir(parents=True, exist_ok=True)

    # Non-media root JSON files that exist in real Takeouts
    _write_json(gp / "remember-list.json", {"entries": [{"text": "Alice is your friend"}]})
    _write_json(gp / "shared_album_comments.json", {"comments": []})
    _write_json(gp / "user-generated-memory-titles.json", {"titles": []})

    # 1. Photos from 2022 - classic .json + truncated .supplemental-metada.json
    y2022 = gp / "Photos from 2022"
    p_beach = y2022 / "IMG_20220615_183000.jpg"
    _make_image(p_beach, (800, 600), (30, 120, 200), "Sunset Beach 2022")
    _write_json(
        y2022 / "IMG_20220615_183000.jpg.json",
        {
            "title": "IMG_20220615_183000.jpg",
            "description": "Evening sunset at Sunny Coast beach",
            "photoTakenTime": {"timestamp": "1655317800"},
            "creationTime": {"timestamp": "1655317900"},
            "geoData": {"latitude": 15.2993, "longitude": 74.1240, "altitude": 5.0},
            "favorited": True,
        },
    )

    p_trunc = y2022 / "VERYLONGFILENAME_2022_MOUNTAIN_HIKE_SUNRISE_01.jpg"
    _make_image(p_trunc, (800, 600), (40, 140, 80), "Mountain Hike")
    _write_json(
        y2022 / "VERYLONGFILENAME_2022_MOUNTAIN_HIKE_SUNRISE_01.jpg.supplemental-metada.json",
        {
            "title": "VERYLONGFILENAME_2022_MOUNTAIN_HIKE_SUNRISE_01.jpg",
            "description": "Morning mountain trail",
            "photoTakenTime": {"timestamp": "1660100000"},
            "geoData": {"latitude": 3.1390, "longitude": 101.6869, "altitude": 100.0},
        },
    )

    # 2. Photos from 2023 - duplicate numbering, -edited, HEIC, JPEG-in-DNG, Motion Photo, Videos
    y2023 = gp / "Photos from 2023"
    p_dup = y2023 / "IMG_001(1).jpg"
    _make_image(p_dup, (640, 480), (180, 90, 40), "Duplicate (1)")
    _write_json(
        y2023 / "IMG_001.jpg(1).json",
        {
            "title": "IMG_001(1).jpg",
            "description": "Transposed duplicate json",
            "photoTakenTime": {"timestamp": "1680000000"},
        },
    )

    p_edited = y2023 / "IMG_002-edited.jpg"
    _make_image(p_edited, (640, 480), (150, 50, 150), "Edited photo")
    _write_json(
        y2023 / "IMG_002.jpg.json",
        {
            "title": "IMG_002.jpg",
            "description": "Edited sidecar fallback",
            "photoTakenTime": {"timestamp": "1681000000"},
        },
    )

    p_heic = y2023 / "IMG_20230501_120000.heic"
    _make_image(p_heic, (800, 600), (100, 150, 180), "HEIC Photo", fmt="HEIF")
    _write_json(
        y2023 / "IMG_20230501_120000.heic.supplemental-metadata.json",
        {
            "title": "IMG_20230501_120000.heic",
            "description": "HEIC sample",
            "photoTakenTime": {"timestamp": "1682942400"},
        },
    )

    # JPEG stored with .DNG extension (real Google Takeout quirk!)
    p_dng = y2023 / "SAMPLE_RAW_01.DNG"
    _make_image(p_dng, (900, 600), (70, 90, 110), "JPEG inside DNG", fmt="JPEG")
    _write_json(
        y2023 / "SAMPLE_RAW_01.DNG.supplemental-metadata.json",
        {
            "title": "SAMPLE_RAW_01.DNG",
            "description": "Camera JPEG-in-DNG",
            "photoTakenTime": {"timestamp": "1683500000"},
        },
    )

    # Pixel Motion Photo (.MP.jpg + .MP video companion)
    p_motion_img = y2023 / "PXL_20230101_120000.MP.jpg"
    p_motion_vid = y2023 / "PXL_20230101_120000.MP"
    _make_image(p_motion_img, (800, 600), (200, 120, 40), "Pixel Motion Still")
    _make_video(p_motion_vid, 2.0, 640, 480, codec="libx264")
    _write_json(
        y2023 / "PXL_20230101_120000.MP.jpg.supplemental-metadata.json",
        {
            "title": "PXL_20230101_120000.MP.jpg",
            "description": "Live motion photo",
            "photoTakenTime": {"timestamp": "1688455805"},
        },
    )

    # Videos in 2023 & 2024
    v_h264 = y2023 / "VID_20230815_160000.mp4"
    _make_video(v_h264, 8.0, 1280, 720, codec="libx264")
    _write_json(
        y2023 / "VID_20230815_160000.mp4.supplemental-metadata.json",
        {
            "title": "VID_20230815_160000.mp4",
            "description": "H.264 720p hiking video",
            "photoTakenTime": {"timestamp": "1692115200"},
            "geoData": {"latitude": 19.0760, "longitude": 72.8777, "altitude": 14.0},
        },
    )

    v_hevc = y2023 / "VID_20230901_100000.mov"
    _make_video(v_hevc, 6.0, 640, 360, codec="libx265")
    _write_json(
        y2023 / "VID_20230901_100000.mov.supplemental-metadata.json",
        {
            "title": "VID_20230901_100000.mov",
            "description": "HEVC MOV needing transcode",
            "photoTakenTime": {"timestamp": "1693562400"},
        },
    )

    # 3. Photos from 2024 - vertical video + short 2s clip
    y2024 = gp / "Photos from 2024"
    v_vert = y2024 / "VID_20240210_090000.mp4"
    _make_video(v_vert, 7.0, 360, 640, codec="libx264")
    _write_json(
        y2024 / "VID_20240210_090000.mp4.supplemental-metadata.json",
        {
            "title": "VID_20240210_090000.mp4",
            "description": "Vertical 9:16 video",
            "photoTakenTime": {"timestamp": "1707555600"},
        },
    )

    v_short = y2024 / "CLIP_20240211_100000.mp4"
    _make_video(v_short, 2.0, 640, 360, codec="libx264")
    _write_json(
        y2024 / "CLIP_20240211_100000.mp4.supplemental-metadata.json",
        {
            "title": "CLIP_20240211_100000.mp4",
            "description": "Very short 2s clip",
            "photoTakenTime": {"timestamp": "1707645600"},
        },
    )

    # 4. Album folders (with duplicate of p_beach + v_h264 + trailing-space album name!)
    alb1 = gp / "Trip to Mountains"
    alb1.mkdir(parents=True, exist_ok=True)
    _write_json(alb1 / "metadata.json", {"title": "Trip to Mountains", "description": "Best trek memories"})
    shutil.copy2(p_trunc, alb1 / p_trunc.name)
    shutil.copy2(v_h264, alb1 / v_h264.name)

    alb2 = gp / "Sample City "  # Intentional trailing space!
    alb2.mkdir(parents=True, exist_ok=True)
    _write_json(alb2 / "metadata.json", {"title": "Sample City", "description": "City photos"})
    p_city = alb2 / "CITY_20240101.png"
    _make_image(p_city, (640, 480), (190, 60, 60), "City Plaza", fmt="PNG")
    _write_json(
        alb2 / "CITY_20240101.png.supplemental-metadata.json",
        {
            "title": "CITY_20240101.png",
            "description": "New Year in Sample City",
            "photoTakenTime": {"timestamp": "1704096000"},
            "geoData": {"latitude": 35.6762, "longitude": 139.6503, "altitude": 40.0},
        },
    )

    # 5. Special folders: Archive, Trash, Locked Folder
    _make_image(gp / "Archive" / "ARCHIVED_01.jpg", (500, 400), (90, 90, 90), "Archived item")
    _make_image(gp / "Trash" / "TRASHED_01.jpg", (500, 400), (60, 30, 30), "Trashed item")
    _make_image(gp / "Locked Folder" / "LOCKED_01.jpg", (500, 400), (20, 20, 50), "Locked item")

    result = {"extracted_takeout": gp}

    if include_zip:
        zip_path = dest_root / "takeout-mock-001.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for file in extracted_base.rglob("*"):
                if file.is_file():
                    zf.write(file, arcname=file.relative_to(extracted_base))
        result["zip_path"] = zip_path

    return result


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", type=Path, default=Path("/tmp/metube_mock_takeout"))
    ap.add_argument("--no-zip", action="store_true")
    args = ap.parse_args()
    out = generate_mock_takeout(args.dest, include_zip=not args.no_zip)
    print(json.dumps({k: str(v) for k, v in out.items()}, indent=2))
