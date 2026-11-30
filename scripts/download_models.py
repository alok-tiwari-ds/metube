"""One-time downloader for offline ONNX CLIP, InsightFace, and GeoNames models into <data_dir>/models/."""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path
from typing import Callable

import httpx

CLIP_FILES = {
    "vision.onnx": "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/vision_model_quantized.onnx",
    "text.onnx": "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/text_model_quantized.onnx",
    "vocab.json": "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/vocab.json",
    "merges.txt": "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/merges.txt",
}

FACE_PACKS = {
    "buffalo_l": {
        "url": "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip",
        "det": "det_10g.onnx",
        "rec": "w600k_r50.onnx",
    },
    "buffalo_s": {
        "url": "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_s.zip",
        "det": "det_500m.onnx",
        "rec": "w600k_mbf.onnx",
    },
}

GEONAMES_FILES = {
    "cities15000.zip": "https://download.geonames.org/export/dump/cities15000.zip",
    "countryInfo.txt": "https://download.geonames.org/export/dump/countryInfo.txt",
}


def _download_file(client: httpx.Client, url: str, dest: Path, log: Callable[[str], None]) -> None:
    if dest.exists() and dest.stat().st_size > 0:
        log(f"  [skip] {dest.name} already exists")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    log(f"  [fetch] {url} -> {dest}")
    with client.stream("GET", url) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as fh:
            for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                fh.write(chunk)
    tmp.replace(dest)


def download_all_models(
    data_dir: Path,
    face_pack: str = "buffalo_l",
    force: bool = False,
    log: Callable[[str], None] = print,
) -> Path:
    models_dir = data_dir / "models"
    clip_dir = models_dir / "clip"
    faces_dir = models_dir / "faces"
    geo_dir = models_dir / "geonames"

    if force:
        for d in (clip_dir, faces_dir, geo_dir):
            if d.exists():
                shutil.rmtree(d)

    with httpx.Client(follow_redirects=True, timeout=120.0) as client:
        log("Downloading CLIP ViT-B/32 quantized ONNX models...")
        for fname, url in CLIP_FILES.items():
            _download_file(client, url, clip_dir / fname, log)

        pack_info = FACE_PACKS.get(face_pack, FACE_PACKS["buffalo_l"])
        log(f"Downloading InsightFace ({face_pack}) ONNX models...")
        det_target = faces_dir / "det.onnx"
        rec_target = faces_dir / "rec.onnx"
        if not (det_target.exists() and rec_target.exists()):
            zip_tmp = faces_dir / f"{face_pack}.zip"
            _download_file(client, pack_info["url"], zip_tmp, log)
            with zipfile.ZipFile(zip_tmp, "r") as zf:
                for member in zf.namelist():
                    base = Path(member).name
                    if base == pack_info["det"]:
                        with zf.open(member) as src, open(det_target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                    elif base == pack_info["rec"]:
                        with zf.open(member) as src, open(rec_target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
            zip_tmp.unlink(missing_ok=True)
            log(f"  [ok] extracted det.onnx & rec.onnx")
        else:
            log("  [skip] faces det.onnx & rec.onnx already exist")

        log("Downloading GeoNames cities15000 offline gazetteer...")
        cities_txt = geo_dir / "cities15000.txt"
        if not cities_txt.exists():
            cities_zip = geo_dir / "cities15000.zip"
            _download_file(client, GEONAMES_FILES["cities15000.zip"], cities_zip, log)
            with zipfile.ZipFile(cities_zip, "r") as zf:
                with zf.open("cities15000.txt") as src, open(cities_txt, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            cities_zip.unlink(missing_ok=True)
        else:
            log("  [skip] cities15000.txt already exists")
        _download_file(client, GEONAMES_FILES["countryInfo.txt"], geo_dir / "countryInfo.txt", log)

    return models_dir


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--face-pack", choices=["buffalo_l", "buffalo_s"], default="buffalo_l")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    download_all_models(args.data_dir, face_pack=args.face_pack, force=args.force)
