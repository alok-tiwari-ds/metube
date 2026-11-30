"""Incremental Google Photos Takeout zip ingestion with zero-extraction deduplication."""
from __future__ import annotations

import json
import shutil
import sqlite3
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from backend.db.database import DatabaseManager, rebuild_fts_for_media
from backend.indexer.dedup import compute_fingerprint, compute_fingerprint_from_stream
from backend.indexer.geocoder import get_geocoder
from backend.indexer.metadata import (
    MOTION_COMPANION_EXTS,
    detect_real_mime,
    extract_photo_metadata,
    extract_video_metadata,
)
from backend.indexer.pipeline import IndexPipeline
from backend.indexer.takeout_inspect import PHOTO_EXTS, VIDEO_EXTS
from backend.indexer.takeout_parser import (
    NON_SIDECAR_JSONS,
    classify_top_folder,
    find_sidecar_json,
    parse_sidecar_json,
    resolve_timestamp,
)
from backend.indexer.thumbnails import (
    generate_photo_thumb_and_preview,
    generate_video_poster,
    generate_video_sprite,
)


def discover_takeout_zips(sources: list[Path]) -> list[Path]:
    """Find Takeout zip files: for directories, match only takeout-*.zip (case-insensitive)."""
    found: list[Path] = []
    seen: set[Path] = set()
    for src in sources:
        if src.is_file():
            if src.suffix.lower() == ".zip":
                res = src.resolve()
                if res not in seen:
                    seen.add(res)
                    found.append(src)
        elif src.is_dir():
            for child in sorted(src.iterdir(), key=lambda p: p.name.lower()):
                if child.is_file() and child.name.lower().startswith("takeout-") and child.suffix.lower() == ".zip":
                    res = child.resolve()
                    if res not in seen:
                        seen.add(res)
                        found.append(child)
    return found


def extract_gp_rel_path(member_name: str) -> str | None:
    """Extract relative path under Google Photos inside a Takeout zip, rejecting unsafe paths."""
    if not member_name or member_name.endswith("/"):
        return None
    norm = member_name.replace("\\", "/")
    if norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
        raise ValueError(f"Unsafe absolute archive path: {member_name}")
    parts = PurePosixPath(norm).parts
    if any(p in ("..", "") for p in parts):
        raise ValueError(f"Unsafe traversal archive path: {member_name}")

    # Match prefixes: Takeout/Takeout/Google Photos/, Takeout/Google Photos/, Google Photos/
    gp_idx: int | None = None
    for i, part in enumerate(parts):
        if part == "Google Photos":
            if i == 0 or parts[:i] == ("Takeout",) or parts[:i] == ("Takeout", "Takeout"):
                gp_idx = i
                break
    if gp_idx is None or gp_idx + 1 >= len(parts):
        return None
    return "/".join(parts[gp_idx + 1 :])


def _safe_dest_path(takeout_root: Path, rel_path: str) -> Path:
    root_res = takeout_root.resolve()
    target = (takeout_root / rel_path).resolve()
    if target != root_res and root_res not in target.parents:
        raise ValueError(f"Unsafe destination path: {rel_path}")
    return target


def _parse_json_bytes(data: bytes) -> dict[str, Any]:
    try:
        raw = json.loads(data.decode("utf-8", errors="replace"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _parse_sidecar_bytes(data: bytes) -> dict[str, Any]:
    raw = _parse_json_bytes(data)
    if not raw:
        return {}

    def _ts(obj: Any) -> int | None:
        if isinstance(obj, dict) and "timestamp" in obj:
            try:
                val = int(obj["timestamp"])
                return val if val > 0 else None
            except (ValueError, TypeError):
                return None
        return None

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

    return {
        "title": raw.get("title") if isinstance(raw.get("title"), str) else None,
        "description": raw.get("description") if isinstance(raw.get("description"), str) else "",
        "photo_taken_ts": _ts(raw.get("photoTakenTime")),
        "creation_ts": _ts(raw.get("creationTime")),
        "lat": lat,
        "lng": lng,
        "favorited": bool(raw.get("favorited", False)),
        "archived": bool(raw.get("archived", False)),
        "trashed": bool(raw.get("trashed", False)),
    }


def _stream_extract_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, dest_path: Path) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_name(dest_path.name + ".tmp")
    with zf.open(info, "r") as rfh, open(tmp_path, "wb") as wfh:
        shutil.copyfileobj(rfh, wfh, length=1024 * 1024)
    tmp_path.replace(dest_path)


def _merge_sidecar_into_existing(
    wconn: sqlite3.Connection,
    media_id: int,
    sidecar: dict[str, Any],
    data_dir: Path,
) -> bool:
    """Fill missing description, GPS/city, favorite, or earlier photoTakenTime without overwriting user edits."""
    row = wconn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    if not row or not sidecar:
        return False

    updates: list[str] = []
    params: list[Any] = []

    if not row["orig_description"] and sidecar.get("description"):
        updates.append("orig_description = ?")
        params.append(sidecar["description"])

    if row["is_favorite"] == 0 and sidecar.get("favorited"):
        updates.append("is_favorite = 1")

    if row["lat"] is None and sidecar.get("lat") is not None and sidecar.get("lng") is not None:
        lat, lng = float(sidecar["lat"]), float(sidecar["lng"])
        city, region, country = get_geocoder().lookup(data_dir, lat, lng)
        updates.extend(["lat = ?", "lng = ?", "location_city = ?", "location_region = ?", "location_country = ?"])
        params.extend([lat, lng, city, region, country])

    if sidecar.get("photo_taken_ts") and int(sidecar["photo_taken_ts"]) > 0:
        ts = int(sidecar["photo_taken_ts"])
        if ts != int(row["taken_at"]):
            dt = datetime.fromtimestamp(ts, tz=timezone.utc)
            updates.extend(["taken_at = ?", "taken_year = ?", "taken_month = ?", "taken_day = ?"])
            params.extend([ts, dt.year, dt.month, dt.day])

    if not updates:
        return False

    params.append(media_id)
    wconn.execute(f"UPDATE media SET {', '.join(updates)} WHERE id = ?", params)
    rebuild_fts_for_media(wconn, media_id)
    return True


def ingest_takeout_zips(
    sources: list[Path],
    takeout_root: Path,
    data_dir: Path,
    db: DatabaseManager,
    *,
    delete_after: bool = False,
    dry_run: bool = False,
    run_thumbs: bool = True,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Incrementally ingest Takeout .zip archives onto takeout_root + metube.db without duplicating existing media."""
    zips = discover_takeout_zips(sources)
    summary: dict[str, Any] = {
        "zips_found": len(zips),
        "zips_processed": 0,
        "new_media": 0,
        "new_bytes": 0,
        "skipped_duplicates": 0,
        "albums_created": 0,
        "album_links_added": 0,
        "sidecars_backfilled": 0,
        "thumbs_generated": 0,
        "errors": 0,
        "dry_run": dry_run,
        "deleted_zips": [],
        "error_details": [],
    }
    if not zips:
        log("No matching takeout-*.zip files found.")
        return summary

    conn = db.get_conn()
    existing_fps: dict[str, int] = {
        r["fingerprint"]: int(r["id"])
        for r in conn.execute("SELECT id, fingerprint FROM media").fetchall()
    }
    album_cache: dict[str, int] = {
        r["source_folder"]: int(r["id"])
        for r in conn.execute("SELECT id, source_folder FROM albums WHERE source_folder IS NOT NULL").fetchall()
    }
    # Map (parent_dir_rel, lower_filename) -> media_id for late-arriving sidecars
    media_by_dir_name: dict[tuple[str, str], tuple[int, str]] = {}
    for r in conn.execute("SELECT id, rel_path, orig_filename FROM media").fetchall():
        p = PurePosixPath(r["rel_path"])
        pdir = "" if str(p.parent) == "." else str(p.parent)
        media_by_dir_name[(pdir, r["orig_filename"].lower())] = (int(r["id"]), r["rel_path"])

    # Pass 1: Pre-index all album metadata.json and item .json sidecars across the entire batch of zips
    album_meta_map: dict[str, tuple[Path, zipfile.ZipInfo]] = {}
    # sidecars_by_dir[(parent_dir_rel)][lower_json_filename] = (exact_json_name, zip_path, ZipInfo, gp_rel_path)
    sidecars_by_dir: dict[str, dict[str, tuple[str, Path, zipfile.ZipInfo, str]]] = {}
    dir_files_lower_by_dir: dict[str, dict[str, str]] = {}

    for zpath in zips:
        try:
            with zipfile.ZipFile(zpath, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    try:
                        rel = extract_gp_rel_path(info.filename)
                    except ValueError as exc:
                        summary["errors"] += 1
                        summary["error_details"].append(f"{zpath.name}: {exc}")
                        continue
                    if not rel:
                        continue
                    p = PurePosixPath(rel)
                    fn = p.name
                    low = fn.lower()
                    pdir = "" if str(p.parent) == "." else str(p.parent)

                    if low == "metadata.json" and len(p.parts) == 2:
                        album_meta_map[p.parts[0]] = (zpath, info)
                    elif low.endswith(".json") and low not in NON_SIDECAR_JSONS:
                        sidecars_by_dir.setdefault(pdir, {})[low] = (fn, zpath, info, rel)
                        dir_files_lower_by_dir.setdefault(pdir, {})[low] = fn
        except zipfile.BadZipFile as exc:
            summary["errors"] += 1
            summary["error_details"].append(f"{zpath.name}: invalid zip ({exc})")

    def _read_zip_member_bytes(zp: Path, info: zipfile.ZipInfo) -> bytes:
        with zipfile.ZipFile(zp, "r") as zf:
            return zf.read(info)

    def _ensure_album(top_folder: str) -> int | None:
        if top_folder in album_cache:
            return album_cache[top_folder]
        cls_info = classify_top_folder(top_folder)
        if not cls_info["is_album"]:
            return None
        title = top_folder.strip() or top_folder
        desc = ""
        if top_folder in album_meta_map:
            zp, inf = album_meta_map[top_folder]
            meta = _parse_json_bytes(_read_zip_member_bytes(zp, inf))
            if isinstance(meta.get("title"), str) and meta["title"].strip():
                title = meta["title"].strip()
            if isinstance(meta.get("description"), str):
                desc = meta["description"]
            if not dry_run:
                dest_meta = _safe_dest_path(takeout_root, f"{top_folder}/metadata.json")
                if not dest_meta.exists():
                    dest_meta.parent.mkdir(parents=True, exist_ok=True)
                    dest_meta.write_bytes(_read_zip_member_bytes(zp, inf))
        if dry_run:
            summary["albums_created"] += 1
            album_cache[top_folder] = -1
            return -1
        with db.write_tx() as wconn:
            cur = wconn.execute(
                """
                INSERT OR IGNORE INTO albums (title, description, source, source_folder, created_at)
                VALUES (?, ?, 'takeout', ?, ?)
                """,
                (title, desc, top_folder, int(time.time())),
            )
            if cur.rowcount > 0:
                summary["albums_created"] += 1
            row = wconn.execute("SELECT id FROM albums WHERE source_folder = ?", (top_folder,)).fetchone()
            alb_id = int(row["id"])
            album_cache[top_folder] = alb_id
            return alb_id

    new_media_ids: list[int] = []
    consumed_sidecars: set[tuple[str, str]] = set()
    clean_zips: list[Path] = []
    geocoder = get_geocoder()

    # Pass 2: Process each zip file sequentially
    for zpath in zips:
        zip_errors = 0
        log(f"Processing {zpath.name} ...")
        try:
            with zipfile.ZipFile(zpath, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    try:
                        rel = extract_gp_rel_path(info.filename)
                    except ValueError as exc:
                        zip_errors += 1
                        summary["errors"] += 1
                        summary["error_details"].append(f"{zpath.name}: {exc}")
                        continue
                    if not rel:
                        continue

                    p = PurePosixPath(rel)
                    fname = p.name
                    ext_low = p.suffix.lower()
                    if ext_low in PHOTO_EXTS:
                        media_type = "photo"
                    elif ext_low in VIDEO_EXTS:
                        media_type = "video"
                    else:
                        continue

                    top_folder = p.parts[0]
                    cls_info = classify_top_folder(top_folder)
                    pdir = "" if str(p.parent) == "." else str(p.parent)

                    # Find matched sidecar JSON across the batch
                    sidecar_dict: dict[str, Any] = {}
                    sidecar_entry: tuple[str, Path, zipfile.ZipInfo, str] | None = None
                    dir_low_map = dir_files_lower_by_dir.get(pdir, {})
                    sidecar_fname = find_sidecar_json(fname, dir_low_map)
                    if sidecar_fname:
                        sidecar_entry = sidecars_by_dir[pdir].get(sidecar_fname.lower())
                        if sidecar_entry:
                            consumed_sidecars.add((pdir, sidecar_fname.lower()))
                            sidecar_dict = _parse_sidecar_bytes(
                                _read_zip_member_bytes(sidecar_entry[1], sidecar_entry[2])
                            )

                    # Stream fingerprint directly from zip without extracting media bytes
                    with zf.open(info, "r") as stream:
                        fp, file_size = compute_fingerprint_from_stream(stream)

                    alb_id = _ensure_album(top_folder) if cls_info["is_album"] else None

                    # Check DB dedup first, then on-disk dedup against unindexed Takeout files
                    existing_mid = existing_fps.get(fp)
                    disk_candidate = _safe_dest_path(takeout_root, rel)
                    disk_same = False
                    if existing_mid is None and disk_candidate.is_file():
                        try:
                            disk_fp, _ = compute_fingerprint(disk_candidate)
                            if disk_fp == fp:
                                disk_same = True
                        except OSError:
                            pass

                    if existing_mid is not None or disk_same:
                        summary["skipped_duplicates"] += 1
                        if not dry_run and existing_mid is not None:
                            with db.write_tx() as wconn:
                                if alb_id is not None and alb_id > 0:
                                    cur = wconn.execute(
                                        "INSERT OR IGNORE INTO album_media (album_id, media_id, sort_order) VALUES (?, ?, 0)",
                                        (alb_id, existing_mid),
                                    )
                                    if cur.rowcount > 0:
                                        summary["album_links_added"] += 1
                                        wconn.execute(
                                            "UPDATE albums SET cover_media_id = COALESCE(cover_media_id, ?) WHERE id = ?",
                                            (existing_mid, alb_id),
                                        )
                                        rebuild_fts_for_media(wconn, existing_mid)
                                if sidecar_dict:
                                    if _merge_sidecar_into_existing(wconn, existing_mid, sidecar_dict, data_dir):
                                        summary["sidecars_backfilled"] += 1
                        continue

                    # Brand new item!
                    summary["new_media"] += 1
                    summary["new_bytes"] += file_size
                    if dry_run:
                        existing_fps[fp] = -1
                        continue

                    # Non-overwriting destination path on external USB drive
                    dest_rel = rel
                    dest_path = disk_candidate
                    if dest_path.exists():
                        disambig_name = f"{p.stem}__{fp[:8]}{p.suffix}"
                        dest_rel = str(p.parent / disambig_name) if pdir else disambig_name
                        dest_path = _safe_dest_path(takeout_root, dest_rel)

                    _stream_extract_member(zf, info, dest_path)

                    # Write matched sidecar JSON alongside if not already present on disk
                    if sidecar_entry is not None:
                        sc_dest = dest_path.parent / sidecar_entry[0]
                        if not sc_dest.exists():
                            sc_dest.write_bytes(_read_zip_member_bytes(sidecar_entry[1], sidecar_entry[2]))

                    # Also check on-disk directory for a pre-existing sidecar if none in zip
                    if not sidecar_dict and dest_path.parent.is_dir():
                        disk_dir_low = {f.name.lower(): f.name for f in dest_path.parent.iterdir() if f.is_file()}
                        disk_sc = find_sidecar_json(dest_path.name, disk_dir_low)
                        if disk_sc:
                            sidecar_dict = parse_sidecar_json(dest_path.parent / disk_sc)

                    mime_type = detect_real_mime(dest_path)
                    if media_type == "photo":
                        meta = extract_photo_metadata(dest_path)
                        duration_ms = None
                        fps = None
                        v_codec = None
                        a_codec = None
                        bitrate = None
                        rotation = 0
                        browser_playable = 1 if mime_type in ("image/jpeg", "image/png", "image/gif", "image/webp", "image/avif") else 0
                        is_companion = 0
                    else:
                        meta = extract_video_metadata(dest_path)
                        duration_ms = meta["duration_ms"]
                        fps = meta["fps"]
                        v_codec = meta["video_codec"]
                        a_codec = meta["audio_codec"]
                        bitrate = meta["bitrate"]
                        rotation = meta["rotation"]
                        browser_playable = meta["browser_playable"]
                        is_companion = 1 if ext_low in MOTION_COMPANION_EXTS else 0

                    lat = sidecar_dict.get("lat") if sidecar_dict.get("lat") is not None else meta.get("lat")
                    lng = sidecar_dict.get("lng") if sidecar_dict.get("lng") is not None else meta.get("lng")
                    city, region, country = geocoder.lookup(data_dir, lat, lng)

                    try:
                        zip_mtime = datetime(*info.date_time, tzinfo=timezone.utc).timestamp()
                    except Exception:
                        zip_mtime = time.time()

                    taken_at = resolve_timestamp(
                        sidecar_dict.get("photo_taken_ts"),
                        meta.get("embedded_ts"),
                        sidecar_dict.get("creation_ts"),
                        fname,
                        zip_mtime,
                    )
                    dt = datetime.fromtimestamp(taken_at, tz=timezone.utc)
                    in_trash = 1 if (cls_info["in_trash"] or sidecar_dict.get("trashed")) else 0
                    is_archived = 1 if (cls_info["is_archived"] or sidecar_dict.get("archived")) else 0
                    now_ts = int(time.time())

                    with db.write_tx() as wconn:
                        cur = wconn.execute(
                            """
                            INSERT INTO media (
                                fingerprint, rel_path, media_type, mime_type, file_size,
                                width, height, duration_ms, fps, video_codec, audio_codec, bitrate, rotation,
                                browser_playable, is_motion_companion, orig_filename,
                                taken_at, taken_year, taken_month, taken_day,
                                camera_make, camera_model, lat, lng,
                                location_city, location_region, location_country,
                                orig_description, in_trash, is_locked, is_archived,
                                is_favorite, is_hidden, indexed_at
                            ) VALUES (
                                ?, ?, ?, ?, ?,
                                ?, ?, ?, ?, ?, ?, ?, ?,
                                ?, ?, ?,
                                ?, ?, ?, ?,
                                ?, ?, ?, ?,
                                ?, ?, ?,
                                ?, ?, ?, ?,
                                ?, ?, ?
                            )
                            """,
                            (
                                fp,
                                dest_rel,
                                media_type,
                                mime_type,
                                file_size,
                                meta.get("width"),
                                meta.get("height"),
                                duration_ms,
                                fps,
                                v_codec,
                                a_codec,
                                bitrate,
                                rotation,
                                browser_playable,
                                is_companion,
                                dest_path.name,
                                taken_at,
                                dt.year,
                                dt.month,
                                dt.day,
                                meta.get("camera_make"),
                                meta.get("camera_model"),
                                lat,
                                lng,
                                city,
                                region,
                                country,
                                sidecar_dict.get("description") or "",
                                in_trash,
                                cls_info["is_locked"],
                                is_archived,
                                1 if sidecar_dict.get("favorited") else 0,
                                in_trash,
                                now_ts,
                            ),
                        )
                        mid = int(cur.lastrowid)
                        existing_fps[fp] = mid
                        media_by_dir_name[(pdir, dest_path.name.lower())] = (mid, dest_rel)
                        new_media_ids.append(mid)

                        if alb_id is not None and alb_id > 0:
                            wconn.execute(
                                "INSERT OR IGNORE INTO album_media (album_id, media_id, sort_order) VALUES (?, ?, 0)",
                                (alb_id, mid),
                            )
                            wconn.execute(
                                "UPDATE albums SET cover_media_id = COALESCE(cover_media_id, ?) WHERE id = ?",
                                (mid, alb_id),
                            )
                            summary["album_links_added"] += 1

                        try:
                            st_dest = dest_path.stat()
                            wconn.execute(
                                """
                                INSERT INTO scanned_files (rel_path, file_size, mtime_ns, fingerprint)
                                VALUES (?, ?, ?, ?)
                                ON CONFLICT(rel_path) DO UPDATE SET
                                    file_size = excluded.file_size,
                                    mtime_ns = excluded.mtime_ns,
                                    fingerprint = excluded.fingerprint
                                """,
                                (dest_rel, int(st_dest.st_size), int(st_dest.st_mtime_ns), fp),
                            )
                        except OSError:
                            pass

                        rebuild_fts_for_media(wconn, mid)

        except Exception as exc:
            zip_errors += 1
            summary["errors"] += 1
            summary["error_details"].append(f"{zpath.name}: {exc}")

        summary["zips_processed"] += 1
        if zip_errors == 0:
            clean_zips.append(zpath)

    # Cross-batch late sidecar arrival: backfill existing DB items whose .json arrived in this batch
    if not dry_run:
        for pdir, sc_map in sidecars_by_dir.items():
            # Index existing media in this dir
            candidates = {name_low: (mid, rel_p) for (d, name_low), (mid, rel_p) in media_by_dir_name.items() if d == pdir}
            if not candidates:
                continue
            dir_low_map = {k: v[0] for k, v in sc_map.items()}
            for media_name_low, (mid, rel_p) in candidates.items():
                matched_sc = find_sidecar_json(media_name_low, dir_low_map)
                if not matched_sc:
                    continue
                if (pdir, matched_sc.lower()) in consumed_sidecars:
                    continue
                sc_fn, zp, zinfo, _ = sc_map[matched_sc.lower()]
                sc_bytes = _read_zip_member_bytes(zp, zinfo)
                sc_dest = _safe_dest_path(takeout_root, rel_p).parent / sc_fn
                if not sc_dest.exists():
                    sc_dest.parent.mkdir(parents=True, exist_ok=True)
                    sc_dest.write_bytes(sc_bytes)
                sc_dict = _parse_sidecar_bytes(sc_bytes)
                with db.write_tx() as wconn:
                    if _merge_sidecar_into_existing(wconn, mid, sc_dict, data_dir):
                        summary["sidecars_backfilled"] += 1

        # Pair any newly ingested Motion Photos
        IndexPipeline(db=db)._pair_motion_photos()

        # Generate thumbnails & YouTube sprite sheets for newly added media
        if run_thumbs and new_media_ids:
            rows = []
            for i in range(0, len(new_media_ids), 500):
                chunk_ids = new_media_ids[i : i + 500]
                ph = ",".join("?" * len(chunk_ids))
                rows.extend(
                    conn.execute(
                        f"SELECT id, rel_path, media_type, mime_type, duration_ms, is_motion_companion FROM media WHERE id IN ({ph})",
                        chunk_ids,
                    ).fetchall()
                )
            for r in rows:
                mid = int(r["id"])
                src = takeout_root / r["rel_path"]
                try:
                    if r["media_type"] == "photo":
                        needs_prev = r["mime_type"] not in ("image/jpeg", "image/png", "image/gif", "image/webp", "image/avif")
                        generate_photo_thumb_and_preview(src, data_dir, mid, needs_preview=needs_prev)
                        with db.write_tx() as wconn:
                            wconn.execute("UPDATE media SET thumb_ready = 1 WHERE id = ?", (mid,))
                    else:
                        generate_video_poster(src, data_dir, mid, r["duration_ms"])
                        sprite_done = 0
                        if r["is_motion_companion"] == 0:
                            generate_video_sprite(src, data_dir, mid, r["duration_ms"])
                            sprite_done = 1
                        with db.write_tx() as wconn:
                            wconn.execute(
                                "UPDATE media SET thumb_ready = 1, sprite_ready = ? WHERE id = ?",
                                (sprite_done, mid),
                            )
                    summary["thumbs_generated"] += 1
                except Exception as exc:
                    summary["errors"] += 1
                    summary["error_details"].append(f"thumb {r['rel_path']}: {exc}")

        db.checkpoint()

        # Append audit record on USB
        hist_path = data_dir / "ingest_history.jsonl"
        hist_entry = {
            "timestamp": int(time.time()),
            "iso": datetime.now(timezone.utc).isoformat(),
            "zips": [z.name for z in zips],
            **{k: v for k, v in summary.items() if k != "deleted_zips"},
        }

        if delete_after:
            for zp in clean_zips:
                try:
                    zp.unlink()
                    summary["deleted_zips"].append(str(zp))
                except OSError as exc:
                    summary["errors"] += 1
                    summary["error_details"].append(f"delete {zp.name}: {exc}")
            hist_entry["deleted_zips"] = summary["deleted_zips"]

        with open(hist_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(hist_entry) + "\n")

    return summary
