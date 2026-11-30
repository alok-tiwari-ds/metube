"""Inspect and safely extract Google Photos Takeout folders or archives (.zip / .tgz)."""
from __future__ import annotations

import os
import shutil
import tarfile
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

PHOTO_EXTS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif",
    ".dng", ".cr2", ".nef", ".bmp", ".tif", ".tiff", ".avif", ".jfif",
}
VIDEO_EXTS = {
    ".mp4", ".mov", ".m4v", ".3gp", ".avi", ".mkv", ".webm",
    ".mts", ".wmv", ".mpg", ".mpeg", ".mp", ".cover", ".mp~2",
}


def inspect_path(target: Path | str) -> dict[str, Any]:
    """Read-only inspection of a USB path: detects extracted Takeout vs .zip/.tgz archives."""
    root = Path(target)
    if not root.exists():
        return {"exists": False, "path": str(root)}

    # Check if root itself or root/Takeout/Google Photos is an extracted Takeout
    extracted_gp: Path | None = None
    for candidate in (
        root,
        root / "Google Photos",
        root / "Takeout" / "Google Photos",
        root / "Takeout" / "Takeout" / "Google Photos",
    ):
        if candidate.is_dir():
            try:
                children = [p.name for p in candidate.iterdir()]
            except OSError:
                children = []
            if any(c.startswith("Photos from ") or c in ("Archive", "Trash") for c in children) or any(
                (candidate / c / "metadata.json").exists() for c in children[:30]
            ):
                extracted_gp = candidate
                break

    archives: list[dict[str, Any]] = []
    if root.is_dir():
        for p in sorted(root.iterdir()):
            low = p.name.lower()
            if p.is_file() and (low.endswith(".zip") or low.endswith(".tgz") or low.endswith(".tar.gz")):
                uncompressed = 0
                entries = 0
                if low.endswith(".zip"):
                    try:
                        with zipfile.ZipFile(p, "r") as zf:
                            infos = zf.infolist()
                            entries = len(infos)
                            uncompressed = sum(i.file_size for i in infos)
                    except Exception:
                        pass
                archives.append(
                    {
                        "name": p.name,
                        "path": str(p),
                        "compressed_bytes": p.stat().st_size,
                        "uncompressed_bytes": uncompressed,
                        "entries": entries,
                    }
                )

    stats: dict[str, Any] = {
        "photos": 0,
        "videos": 0,
        "json_sidecars": 0,
        "albums": 0,
        "year_folders": 0,
        "total_bytes": 0,
        "top_extensions": [],
    }
    if extracted_gp is not None:
        ext_counts: Counter[str] = Counter()
        for entry in extracted_gp.iterdir():
            if entry.is_dir():
                if entry.name.startswith("Photos from "):
                    stats["year_folders"] += 1
                elif entry.name not in ("Trash", "Locked Folder", "Archive"):
                    stats["albums"] += 1
        for dp, _, fns in os.walk(extracted_gp):
            for fn in fns:
                fp = Path(dp) / fn
                try:
                    stats["total_bytes"] += fp.stat().st_size
                except OSError:
                    pass
                ext = Path(fn.lower()).suffix
                ext_counts[ext] += 1
                if ext == ".json":
                    stats["json_sidecars"] += 1
                elif ext in PHOTO_EXTS:
                    stats["photos"] += 1
                elif ext in VIDEO_EXTS:
                    stats["videos"] += 1
        stats["top_extensions"] = ext_counts.most_common(15)

    try:
        usage = shutil.disk_usage(root if root.is_dir() else root.parent)
        free_bytes, total_bytes = usage.free, usage.total
    except OSError:
        free_bytes, total_bytes = 0, 0

    mode = "extracted" if extracted_gp else ("archives" if archives else "unknown")
    return {
        "exists": True,
        "path": str(root),
        "mode": mode,
        "extracted_google_photos_path": str(extracted_gp) if extracted_gp else None,
        "archives": archives,
        "stats": stats,
        "disk_free_bytes": free_bytes,
        "disk_total_bytes": total_bytes,
    }


def _safe_target(dest_dir: Path, member_name: str) -> Path | None:
    """Prevent zip-slip path traversal."""
    cleaned = member_name.lstrip("/\\")
    if not cleaned:
        return None
    target = (dest_dir / cleaned).resolve()
    dest_resolved = dest_dir.resolve()
    if target != dest_resolved and dest_resolved not in target.parents:
        raise ValueError(f"Unsafe archive member path: {member_name}")
    return target


def extract_archives(archive_dir: Path | str, dest_dir: Path | str, skip_existing: bool = True) -> dict[str, Any]:
    """Resumable safe extraction of .zip / .tgz Takeout archives directly onto USB destination."""
    src = Path(archive_dir)
    dst = Path(dest_dir)
    dst.mkdir(parents=True, exist_ok=True)

    archives = sorted(
        p for p in src.iterdir()
        if p.is_file() and p.name.lower().endswith((".zip", ".tgz", ".tar.gz"))
    )
    extracted_files = 0
    skipped_files = 0

    for arc in archives:
        low = arc.name.lower()
        if low.endswith(".zip"):
            with zipfile.ZipFile(arc, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    target = _safe_target(dst, info.filename)
                    if target is None:
                        continue
                    if skip_existing and target.exists() and target.stat().st_size == info.file_size:
                        skipped_files += 1
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as rfh, open(target, "wb") as wfh:
                        shutil.copyfileobj(rfh, wfh, length=1024 * 1024)
                    extracted_files += 1
        else:
            with tarfile.open(arc, "r:*") as tf:
                for member in tf.getmembers():
                    if not member.isfile():
                        continue
                    target = _safe_target(dst, member.name)
                    if target is None:
                        continue
                    if skip_existing and target.exists() and target.stat().st_size == member.size:
                        skipped_files += 1
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    rfh = tf.extractfile(member)
                    if rfh is not None:
                        with rfh, open(target, "wb") as wfh:
                            shutil.copyfileobj(rfh, wfh, length=1024 * 1024)
                        extracted_files += 1

    return {
        "archives_processed": len(archives),
        "extracted_files": extracted_files,
        "skipped_files": skipped_files,
        "dest_dir": str(dst),
    }
