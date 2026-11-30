"""Google Photos Takeout JSON sidecar matching, album metadata, and timestamp resolution."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

NON_SIDECAR_JSONS = {
    "metadata.json",
    "remember-list.json",
    "shared_album_comments.json",
    "user-generated-memory-titles.json",
    "print-subscriptions.json",
}

SUPPLEMENTAL_SUFFIXES = (
    ".supplemental-metadata.json",
    ".supplemental-metadat.json",
    ".supplemental-metada.json",
    ".supplemental-metad.json",
    ".supplemental-meta.json",
    ".supplemental-met.json",
    ".supplemental-me.json",
    ".supplemental-m.json",
    ".supplemental-.json",
    ".supplemental.json",
    ".supplementa.json",
    ".supplement.json",
    ".supplemen.json",
    ".suppleme.json",
    ".supplem.json",
    ".supple.json",
    ".suppl.json",
    ".supp.json",
    ".sup.json",
    ".su.json",
    ".s.json",
    ".json",
)

_DUP_RE = re.compile(r"^(.*?)(\(\d+\))(\.[^.]+)$")
_EDITED_RE = re.compile(r"^(.*?)-(?:edited|EFFECTS|ANIMATION|COLLAGE|PANO)(\.[^.]+)$", re.IGNORECASE)

# Common filename date patterns
_FN_PATTERNS = [
    # IMG_20220615_183000 / PXL_20230101_120000123 / VID_20230815_160000
    re.compile(r"(?:IMG|PXL|VID|PANO|MVIMG|CLIP|SCREENSHOT|SCREENV|R\d+)[_-](\d{4})(\d{2})(\d{2})[_-]?(\d{2})(\d{2})(\d{2})", re.IGNORECASE),
    # 20220615_183000
    re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})[_-](\d{2})(\d{2})(\d{2})(?!\d)"),
    # 2022-06-15 18.30.00 or 2022-06-15_18-30-00
    re.compile(r"(\d{4})-(\d{2})-(\d{2})[\s_T](\d{2})[.:_-](\d{2})[.:_-](\d{2})"),
    # Date-only: YYYY-MM-DD or YYYYMMDD
    re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)"),
    re.compile(r"(?<!\d)(19\d{2}|20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)"),
]


def find_sidecar_json(filename: str, dir_files_lower: dict[str, str]) -> str | None:
    """Locate the Takeout JSON sidecar filename inside the same directory.

    dir_files_lower maps lowercase filename -> exact filename on disk.
    Implements all 5 Google Takeout sidecar naming strategies.
    """
    # 1 & 2. Exact match + truncated .supplemental-metadata variants
    for suf in SUPPLEMENTAL_SUFFIXES:
        cand = (filename + suf).lower()
        if cand in dir_files_lower:
            return dir_files_lower[cand]

    # 3. Numbered duplicate transposition: IMG_001(1).jpg -> IMG_001.jpg(1).json / .supplemental-metadata(1).json
    m_dup = _DUP_RE.match(filename)
    if m_dup:
        stem, num_tag, ext = m_dup.groups()
        base_no_num = f"{stem}{ext}"
        for suf in SUPPLEMENTAL_SUFFIXES:
            # e.g. IMG_001.jpg.supplemental-metadata(1).json or IMG_001.jpg(1).json
            cand1 = f"{base_no_num}{suf[:-5]}{num_tag}.json".lower()
            if cand1 in dir_files_lower:
                return dir_files_lower[cand1]
            cand2 = f"{base_no_num}{num_tag}{suf}".lower()
            if cand2 in dir_files_lower:
                return dir_files_lower[cand2]

    # 4. Edited suffix fallback: IMG_002-edited.jpg -> IMG_002.jpg.json
    m_edit = _EDITED_RE.match(filename)
    if m_edit:
        stem, ext = m_edit.groups()
        orig_name = f"{stem}{ext}"
        for suf in SUPPLEMENTAL_SUFFIXES:
            cand = (orig_name + suf).lower()
            if cand in dir_files_lower:
                return dir_files_lower[cand]

    # 5. Truncated 46-char Takeout prefix or extension swap (.heic -> .jpg.json)
    stem_only = Path(filename).stem.lower()
    if len(stem_only) >= 8:
        prefix46 = filename[:46].lower()
        for low_name, exact_name in dir_files_lower.items():
            if not low_name.endswith(".json") or low_name in NON_SIDECAR_JSONS:
                continue
            if low_name.startswith(prefix46) or low_name.startswith(stem_only + "."):
                return exact_name

    return None


def parse_sidecar_json(json_path: Path) -> dict[str, Any]:
    """Extract normalized metadata fields from a Takeout item JSON sidecar."""
    try:
        raw = json.loads(json_path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {}

    if not isinstance(raw, dict):
        return {}

    def _ts(obj: Any) -> int | None:
        if isinstance(obj, dict) and "timestamp" in obj:
            try:
                val = int(obj["timestamp"])
                return val if val > 0 else None
            except (ValueError, TypeError):
                return None
        return None

    photo_taken_ts = _ts(raw.get("photoTakenTime"))
    creation_ts = _ts(raw.get("creationTime"))

    lat: float | None = None
    lng: float | None = None
    for geo_key in ("geoDataExif", "geoData"):
        geo = raw.get(geo_key)
        if isinstance(geo, dict):
            try:
                la = float(geo.get("latitude", 0.0))
                lo = float(geo.get("longitude", 0.0))
                if abs(la) > 1e-6 or abs(lo) > 1e-6:
                    lat, lng = la, lo
                    break
            except (TypeError, ValueError):
                pass

    people_names: list[str] = []
    people = raw.get("people")
    if isinstance(people, list):
        for p in people:
            if isinstance(p, dict) and isinstance(p.get("name"), str) and p["name"].strip():
                people_names.append(p["name"].strip())

    return {
        "title": raw.get("title") if isinstance(raw.get("title"), str) else None,
        "description": raw.get("description") if isinstance(raw.get("description"), str) else "",
        "photo_taken_ts": photo_taken_ts,
        "creation_ts": creation_ts,
        "lat": lat,
        "lng": lng,
        "favorited": bool(raw.get("favorited", False)),
        "archived": bool(raw.get("archived", False)),
        "trashed": bool(raw.get("trashed", False)),
        "people_names": people_names,
    }


def parse_album_metadata(folder_path: Path) -> dict[str, Any]:
    """Read Takeout album metadata.json if present."""
    meta_file = folder_path / "metadata.json"
    fallback_title = folder_path.name.strip() or folder_path.name
    if not meta_file.exists():
        return {"title": fallback_title, "description": ""}
    try:
        raw = json.loads(meta_file.read_text(encoding="utf-8", errors="replace"))
        title = raw.get("title") if isinstance(raw.get("title"), str) and raw.get("title").strip() else fallback_title
        desc = raw.get("description") if isinstance(raw.get("description"), str) else ""
        return {"title": title.strip(), "description": desc}
    except Exception:
        return {"title": fallback_title, "description": ""}


def parse_timestamp_from_filename(filename: str) -> int | None:
    """Attempt to extract UTC timestamp from common camera/phone filename patterns."""
    for pat in _FN_PATTERNS:
        m = pat.search(filename)
        if not m:
            continue
        groups = m.groups()
        try:
            year, month, day = int(groups[0]), int(groups[1]), int(groups[2])
            if not (1950 <= year <= 2035 and 1 <= month <= 12 and 1 <= day <= 31):
                continue
            if len(groups) >= 6:
                hh, mm, ss = int(groups[3]), int(groups[4]), int(groups[5])
                if not (0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59):
                    hh, mm, ss = 12, 0, 0
            else:
                hh, mm, ss = 12, 0, 0
            dt = datetime(year, month, day, hh, mm, ss, tzinfo=timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            continue
    return None


def resolve_timestamp(
    sidecar_taken_ts: int | None,
    embedded_ts: int | None,
    sidecar_creation_ts: int | None,
    filename: str,
    file_mtime: float,
) -> int:
    """Timestamp priority hierarchy:
    1. Takeout JSON photoTakenTime
    2. EXIF DateTimeOriginal / FFprobe creation_time
    3. Takeout JSON creationTime
    4. Filename regex
    5. File mtime
    """
    for cand in (sidecar_taken_ts, embedded_ts, sidecar_creation_ts):
        if cand is not None and cand > 0:
            return int(cand)
    fn_ts = parse_timestamp_from_filename(filename)
    if fn_ts is not None:
        return fn_ts
    return max(0, int(file_mtime))


def classify_top_folder(top_folder_name: str) -> dict[str, Any]:
    """Determine if a top-level folder under Google Photos is Year, Special, or Album."""
    stripped = top_folder_name.strip()
    if stripped == "Trash":
        return {"kind": "trash", "in_trash": 1, "is_locked": 0, "is_archived": 0, "is_album": False}
    if stripped == "Locked Folder":
        return {"kind": "locked", "in_trash": 0, "is_locked": 1, "is_archived": 0, "is_album": False}
    if stripped == "Archive":
        return {"kind": "archive", "in_trash": 0, "is_locked": 0, "is_archived": 1, "is_album": False}
    if stripped.startswith("Photos from "):
        return {"kind": "year", "in_trash": 0, "is_locked": 0, "is_archived": 0, "is_album": False}
    return {"kind": "album", "in_trash": 0, "is_locked": 0, "is_archived": 0, "is_album": True}
