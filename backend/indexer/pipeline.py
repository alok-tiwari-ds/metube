"""Resumable 3-stage background indexing pipeline (Stage 1: Scan/DB, Stage 2: Thumbs/Sprites, Stage 3: CLIP+Faces)."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from backend.config import MeTubeConfig, load_config
from backend.db.database import DatabaseManager, get_db_manager, rebuild_fts_for_media
from backend.indexer.ai_clip import get_clip_embedder, get_clip_store
from backend.indexer.ai_faces import (
    get_face_embedder,
    get_face_store,
    recluster_faces,
    save_face_crop,
)
from backend.indexer.dedup import compute_fingerprint
from backend.indexer.geocoder import get_geocoder
from backend.indexer.metadata import (
    MOTION_COMPANION_EXTS,
    detect_real_mime,
    extract_photo_metadata,
    extract_video_metadata,
    motion_photo_stem,
)
from backend.indexer.takeout_inspect import PHOTO_EXTS, VIDEO_EXTS
from backend.indexer.takeout_parser import (
    NON_SIDECAR_JSONS,
    classify_top_folder,
    find_sidecar_json,
    parse_album_metadata,
    parse_sidecar_json,
    resolve_timestamp,
)
from backend.indexer.thumbnails import (
    _open_image_best,
    generate_photo_thumb_and_preview,
    generate_video_poster,
    generate_video_sprite,
    preview_path,
    sprite_json_path,
    sprite_webp_path,
    thumb_path,
)


class IndexPipeline:
    """Manages background indexing with start, pause, resume, stop, and live status."""

    def __init__(self, db: DatabaseManager | None = None) -> None:
        self._db = db or get_db_manager()
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop_evt = threading.Event()
        self._pause_evt = threading.Event()  # Set = paused
        self._status: dict[str, Any] = {
            "running": False,
            "paused": False,
            "stage": "idle",
            "requested_stage": "all",
            "processed": 0,
            "total": 0,
            "current_item": "",
            "errors": 0,
            "last_error": None,
            "started_at": None,
            "finished_at": None,
            "items_per_sec": 0.0,
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def _update(self, **kwargs: Any) -> None:
        with self._lock:
            self._status.update(kwargs)

    def start(self, stage: str = "all", limit: int | None = None, cfg: MeTubeConfig | None = None) -> bool:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            self._stop_evt.clear()
            self._pause_evt.clear()
            self._status.update(
                {
                    "running": True,
                    "paused": False,
                    "stage": stage,
                    "requested_stage": stage,
                    "processed": 0,
                    "total": 0,
                    "current_item": "Starting...",
                    "errors": 0,
                    "last_error": None,
                    "started_at": int(time.time()),
                    "finished_at": None,
                    "items_per_sec": 0.0,
                }
            )
            config = cfg or load_config()
            self._thread = threading.Thread(
                target=self._run_worker,
                args=(stage, limit, config),
                name="metube-indexer",
                daemon=True,
            )
            self._thread.start()
            return True

    def pause(self) -> None:
        self._pause_evt.set()
        self._update(paused=True)

    def resume(self) -> None:
        self._pause_evt.clear()
        self._update(paused=False)

    def stop(self, timeout: float = 10.0) -> None:
        self._stop_evt.set()
        self._pause_evt.clear()
        th = self._thread
        if th and th.is_alive() and threading.current_thread() is not th:
            th.join(timeout=timeout)

    def _wait_if_paused(self) -> bool:
        """Wait while paused; returns True if stop was requested."""
        while self._pause_evt.is_set():
            if self._stop_evt.is_set():
                return True
            time.sleep(0.2)
        return self._stop_evt.is_set()

    def _run_worker(self, stage: str, limit: int | None, cfg: MeTubeConfig) -> None:
        try:
            if not cfg.takeout_path or not cfg.data_dir:
                raise RuntimeError("Takeout path or data directory not configured")
            takeout_root = Path(cfg.takeout_path)
            data_dir = Path(cfg.data_dir)
            if not takeout_root.is_dir():
                raise RuntimeError(f"Takeout path missing: {takeout_root}")

            if stage in ("1", "scan", "all"):
                self._run_stage1_scan(takeout_root, data_dir, limit=limit)
            if not self._stop_evt.is_set() and stage in ("2", "thumbs", "all"):
                self._run_stage2_thumbs(
                    takeout_root,
                    data_dir,
                    limit=limit,
                    workers=max(4, min(6, (os.cpu_count() or 6) - 2)),
                )
            if not self._stop_evt.is_set() and stage in ("3", "ai", "all"):
                self._run_stage3_ai(takeout_root, data_dir, cfg, limit=limit)
        except Exception as exc:
            self._update(last_error=str(exc), errors=self._status["errors"] + 1)
        finally:
            try:
                get_clip_store().save()
                get_face_store().save()
                self._db.checkpoint()
            except Exception:
                pass
            self._update(
                running=False,
                paused=False,
                stage="idle",
                current_item="",
                finished_at=int(time.time()),
            )

    def _run_stage1_scan(self, takeout_root: Path, data_dir: Path, limit: int | None = None) -> None:
        self._update(stage="stage1_scan", processed=0, total=0, current_item="Scanning files...")
        geocoder = get_geocoder()

        conn = self._db.get_conn()
        existing_fps: dict[str, tuple[int, str, int]] = {}
        canonical_by_path: dict[str, tuple[int, str]] = {}
        for r in conn.execute("SELECT id, fingerprint, rel_path, file_size, in_trash FROM media").fetchall():
            existing_fps[r["fingerprint"]] = (int(r["id"]), r["rel_path"], int(r["in_trash"]))
            canonical_by_path[r["rel_path"]] = (int(r["file_size"]), r["fingerprint"])

        scanned_cache: dict[str, tuple[int, int, str]] = {
            r["rel_path"]: (int(r["file_size"]), int(r["mtime_ns"]), r["fingerprint"])
            for r in conn.execute("SELECT rel_path, file_size, mtime_ns, fingerprint FROM scanned_files").fetchall()
        }
        existing_album_links: set[tuple[int, int]] = {
            (int(r["album_id"]), int(r["media_id"]))
            for r in conn.execute("SELECT album_id, media_id FROM album_media").fetchall()
        }
        album_cache: dict[str, int] = {
            r["source_folder"]: int(r["id"])
            for r in conn.execute("SELECT id, source_folder FROM albums WHERE source_folder IS NOT NULL").fetchall()
        }

        # Pre-collect directories & media paths (Photos from YYYY first so canonical year copies lead)
        media_entries: list[tuple[Path, str, str, dict[str, str]]] = []
        for dirpath, dirnames, filenames in os.walk(takeout_root):
            dirnames.sort(key=lambda d: (0 if d.startswith("Photos from ") else 1, d))
            if self._wait_if_paused():
                return
            dp = Path(dirpath)
            dir_files_lower = {fn.lower(): fn for fn in filenames}
            for fn in sorted(filenames):
                ext = Path(fn).suffix.lower()
                if ext in PHOTO_EXTS:
                    mtype = "photo"
                elif ext in VIDEO_EXTS:
                    mtype = "video"
                else:
                    continue
                media_entries.append((dp / fn, mtype, fn, dir_files_lower))
                if limit and len(media_entries) >= limit:
                    break
            if limit and len(media_entries) >= limit:
                break

        total = len(media_entries)
        self._update(total=total, processed=0)
        t0 = time.monotonic()

        batch_ops: list[tuple[str, Any]] = []
        processed = 0

        # Ensure all Takeout album folders exist in albums table first
        with self._db.write_tx() as wconn:
            now = int(time.time())
            for entry in sorted(takeout_root.iterdir(), key=lambda p: p.name):
                if not entry.is_dir():
                    continue
                cls_info = classify_top_folder(entry.name)
                if cls_info["is_album"] and entry.name not in album_cache:
                    meta = parse_album_metadata(entry)
                    cur = wconn.execute(
                        """
                        INSERT INTO albums (title, description, source, source_folder, created_at)
                        VALUES (?, ?, 'takeout', ?, ?)
                        """,
                        (meta["title"], meta["description"], entry.name, now),
                    )
                    album_cache[entry.name] = int(cur.lastrowid)

        pending_rows: list[dict[str, Any]] = []
        pending_album_links: list[tuple[int, str]] = []  # (album_id, fingerprint)
        pending_scanned: list[tuple[str, int, int, str]] = []  # (rel_path, size, mtime_ns, fp)

        def _flush_batch() -> None:
            if not pending_rows and not pending_album_links and not pending_scanned:
                return
            now_ts = int(time.time())
            touched_ids: list[int] = []
            with self._db.write_tx() as wconn:
                for item in pending_rows:
                    fp = item["fingerprint"]
                    if fp in existing_fps:
                        continue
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
                            item["rel_path"],
                            item["media_type"],
                            item["mime_type"],
                            item["file_size"],
                            item["width"],
                            item["height"],
                            item["duration_ms"],
                            item["fps"],
                            item["video_codec"],
                            item["audio_codec"],
                            item["bitrate"],
                            item["rotation"],
                            item["browser_playable"],
                            item["is_motion_companion"],
                            item["orig_filename"],
                            item["taken_at"],
                            item["taken_year"],
                            item["taken_month"],
                            item["taken_day"],
                            item["camera_make"],
                            item["camera_model"],
                            item["lat"],
                            item["lng"],
                            item["location_city"],
                            item["location_region"],
                            item["location_country"],
                            item["orig_description"],
                            item["in_trash"],
                            item["is_locked"],
                            item["is_archived"],
                            item["is_favorite"],
                            item["in_trash"],  # hidden if in Trash
                            now_ts,
                        ),
                    )
                    mid = int(cur.lastrowid)
                    existing_fps[fp] = (mid, item["rel_path"], item["in_trash"])
                    touched_ids.append(mid)

                for alb_id, fp in pending_album_links:
                    if fp in existing_fps:
                        mid = existing_fps[fp][0]
                        if (alb_id, mid) not in existing_album_links:
                            cur = wconn.execute(
                                "INSERT OR IGNORE INTO album_media (album_id, media_id, sort_order) VALUES (?, ?, 0)",
                                (alb_id, mid),
                            )
                            existing_album_links.add((alb_id, mid))
                            if cur.rowcount > 0:
                                wconn.execute(
                                    "UPDATE albums SET cover_media_id = COALESCE(cover_media_id, ?) WHERE id = ?",
                                    (mid, alb_id),
                                )
                                touched_ids.append(mid)

                for rp, sz, mns, sfp in pending_scanned:
                    wconn.execute(
                        """
                        INSERT INTO scanned_files (rel_path, file_size, mtime_ns, fingerprint)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(rel_path) DO UPDATE SET
                            file_size = excluded.file_size,
                            mtime_ns = excluded.mtime_ns,
                            fingerprint = excluded.fingerprint
                        """,
                        (rp, sz, mns, sfp),
                    )
                    scanned_cache[rp] = (sz, mns, sfp)

                for mid in set(touched_ids):
                    rebuild_fts_for_media(wconn, mid)

            pending_rows.clear()
            pending_album_links.clear()
            pending_scanned.clear()

        for file_path, media_type, fname, dir_files_lower in media_entries:
            if self._wait_if_paused():
                _flush_batch()
                return

            processed += 1
            rel_path = file_path.relative_to(takeout_root).as_posix()
            top_folder = file_path.relative_to(takeout_root).parts[0]
            cls_info = classify_top_folder(top_folder)

            try:
                st = file_path.stat()
                file_size = int(st.st_size)
                mtime_ns = int(st.st_mtime_ns)
            except OSError as exc:
                self._update(errors=self._status["errors"] + 1, last_error=str(exc))
                continue

            cached = scanned_cache.get(rel_path)
            if cached is not None and cached[0] == file_size and cached[1] == mtime_ns:
                fp = cached[2]
            else:
                canon = canonical_by_path.get(rel_path)
                if canon is not None and canon[0] == file_size:
                    fp = canon[1]
                    pending_scanned.append((rel_path, file_size, mtime_ns, fp))
                else:
                    try:
                        fp, file_size = compute_fingerprint(file_path)
                    except OSError as exc:
                        self._update(errors=self._status["errors"] + 1, last_error=str(exc))
                        continue
                    pending_scanned.append((rel_path, file_size, mtime_ns, fp))

            alb_id = album_cache.get(top_folder) if cls_info["is_album"] else None
            if alb_id is not None:
                ex = existing_fps.get(fp)
                if ex is None or (alb_id, ex[0]) not in existing_album_links:
                    pending_album_links.append((alb_id, fp))

            if fp in existing_fps or any(r["fingerprint"] == fp for r in pending_rows):
                # If already indexed and we have a non-trash canonical copy, prefer non-trash rel_path
                if fp in existing_fps and existing_fps[fp][2] == 1 and cls_info["in_trash"] == 0:
                    mid = existing_fps[fp][0]
                    with self._db.write_tx() as wconn:
                        wconn.execute(
                            "UPDATE media SET rel_path = ?, in_trash = 0, is_hidden = 0 WHERE id = ?",
                            (rel_path, mid),
                        )
                    existing_fps[fp] = (mid, rel_path, 0)
            else:
                sidecar_name = find_sidecar_json(fname, dir_files_lower)
                sidecar = parse_sidecar_json(file_path.parent / sidecar_name) if sidecar_name else {}

                mime_type = detect_real_mime(file_path)
                ext_low = file_path.suffix.lower()

                if media_type == "photo":
                    meta = extract_photo_metadata(file_path)
                    duration_ms = None
                    fps = None
                    v_codec = None
                    a_codec = None
                    bitrate = None
                    rotation = 0
                    browser_playable = 1 if mime_type in ("image/jpeg", "image/png", "image/gif", "image/webp", "image/avif") else 0
                    is_companion = 0
                else:
                    meta = extract_video_metadata(file_path)
                    duration_ms = meta["duration_ms"]
                    fps = meta["fps"]
                    v_codec = meta["video_codec"]
                    a_codec = meta["audio_codec"]
                    bitrate = meta["bitrate"]
                    rotation = meta["rotation"]
                    browser_playable = meta["browser_playable"]
                    is_companion = 1 if ext_low in MOTION_COMPANION_EXTS else 0

                lat = sidecar.get("lat") if sidecar.get("lat") is not None else meta.get("lat")
                lng = sidecar.get("lng") if sidecar.get("lng") is not None else meta.get("lng")
                city, region, country = geocoder.lookup(data_dir, lat, lng)

                try:
                    mtime = file_path.stat().st_mtime
                except OSError:
                    mtime = time.time()

                taken_at = resolve_timestamp(
                    sidecar.get("photo_taken_ts"),
                    meta.get("embedded_ts"),
                    sidecar.get("creation_ts"),
                    fname,
                    mtime,
                )
                dt = datetime.fromtimestamp(taken_at, tz=timezone.utc)

                in_trash = 1 if (cls_info["in_trash"] or sidecar.get("trashed")) else 0
                is_archived = 1 if (cls_info["is_archived"] or sidecar.get("archived")) else 0

                pending_rows.append(
                    {
                        "fingerprint": fp,
                        "rel_path": rel_path,
                        "media_type": media_type,
                        "mime_type": mime_type,
                        "file_size": file_size,
                        "width": meta.get("width"),
                        "height": meta.get("height"),
                        "duration_ms": duration_ms,
                        "fps": fps,
                        "video_codec": v_codec,
                        "audio_codec": a_codec,
                        "bitrate": bitrate,
                        "rotation": rotation,
                        "browser_playable": browser_playable,
                        "is_motion_companion": is_companion,
                        "orig_filename": fname,
                        "taken_at": taken_at,
                        "taken_year": dt.year,
                        "taken_month": dt.month,
                        "taken_day": dt.day,
                        "camera_make": meta.get("camera_make"),
                        "camera_model": meta.get("camera_model"),
                        "lat": lat,
                        "lng": lng,
                        "location_city": city,
                        "location_region": region,
                        "location_country": country,
                        "orig_description": sidecar.get("description") or "",
                        "in_trash": in_trash,
                        "is_locked": cls_info["is_locked"],
                        "is_archived": is_archived,
                        "is_favorite": 1 if sidecar.get("favorited") else 0,
                    }
                )

            if len(pending_rows) >= 100 or len(pending_album_links) >= 200 or len(pending_scanned) >= 300:
                _flush_batch()
                elapsed = max(0.01, time.monotonic() - t0)
                self._update(processed=processed, current_item=rel_path, items_per_sec=round(processed / elapsed, 1))
            elif processed % 25 == 0:
                elapsed = max(0.01, time.monotonic() - t0)
                self._update(processed=processed, current_item=rel_path, items_per_sec=round(processed / elapsed, 1))

        _flush_batch()
        self._pair_motion_photos()
        elapsed = max(0.01, time.monotonic() - t0)
        self._update(processed=processed, items_per_sec=round(processed / elapsed, 1))

    def _pair_motion_photos(self) -> None:
        """Link paired Pixel Motion Photos (.MP/.COVER) and Live Photos (.HEIC + <=4s .MOV) to their still images."""
        conn = self._db.get_conn()
        photos = conn.execute(
            "SELECT id, rel_path, orig_filename, taken_at FROM media WHERE media_type = 'photo' AND motion_video_id IS NULL"
        ).fetchall()
        videos = conn.execute(
            """
            SELECT id, rel_path, orig_filename, taken_at, duration_ms, is_motion_companion
            FROM media
            WHERE media_type = 'video' AND (is_motion_companion = 1 OR (duration_ms IS NOT NULL AND duration_ms <= 4200))
            """
        ).fetchall()

        if not photos or not videos:
            return

        # Index videos by (parent_dir, normalized_stem)
        vid_by_dir_stem: dict[tuple[str, str], list[sqlite3.Row]] = {}
        for v in videos:
            pdir = str(Path(v["rel_path"]).parent)
            stem = motion_photo_stem(v["orig_filename"])
            vid_by_dir_stem.setdefault((pdir, stem), []).append(v)

        updates: list[tuple[int, int]] = []  # (video_id, photo_id)
        companion_ids: list[int] = []
        for ph in photos:
            pdir = str(Path(ph["rel_path"]).parent)
            stem = motion_photo_stem(ph["orig_filename"])
            cands = vid_by_dir_stem.get((pdir, stem))
            if not cands:
                continue
            # Match if explicit .MP/.COVER or timestamp within 3 seconds
            for v in cands:
                if v["is_motion_companion"] == 1 or abs(int(v["taken_at"]) - int(ph["taken_at"])) <= 3:
                    updates.append((int(v["id"]), int(ph["id"])))
                    companion_ids.append(int(v["id"]))
                    break

        if updates:
            with self._db.write_tx() as wconn:
                for vid_id, ph_id in updates:
                    wconn.execute("UPDATE media SET motion_video_id = ? WHERE id = ?", (vid_id, ph_id))
                for vid_id in set(companion_ids):
                    wconn.execute("UPDATE media SET is_motion_companion = 1 WHERE id = ?", (vid_id,))

    def _run_stage2_thumbs(
        self,
        takeout_root: Path,
        data_dir: Path,
        limit: int | None = None,
        workers: int = 5,
    ) -> None:
        from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

        self._update(stage="stage2_thumbs", processed=0, total=0, current_item="Preparing thumbnails...")
        conn = self._db.get_conn()
        sql = """
            SELECT id, rel_path, media_type, mime_type, duration_ms, is_motion_companion, thumb_ready, sprite_ready
            FROM media
            WHERE thumb_ready = 0 OR (media_type = 'video' AND is_motion_companion = 0 AND sprite_ready = 0)
            ORDER BY taken_at DESC
        """
        if limit:
            sql += f" LIMIT {int(limit)}"
        rows = conn.execute(sql).fetchall()
        total = len(rows)
        self._update(total=total, processed=0)
        if total == 0:
            return
        t0 = time.monotonic()

        photo_rows = [r for r in rows if r["media_type"] == "photo"]
        video_rows = [r for r in rows if r["media_type"] != "photo"]

        state_lock = threading.Lock()
        pending_updates: list[tuple[int, int]] = []  # (sprite_ready, media_id)
        done_count = 0

        def _flush_thumb_batch() -> None:
            with state_lock:
                if not pending_updates:
                    return
                batch = list(pending_updates)
                pending_updates.clear()
            with self._db.write_tx() as wconn:
                wconn.executemany(
                    "UPDATE media SET thumb_ready = 1, sprite_ready = ? WHERE id = ?",
                    batch,
                )

        def _process_one(r: sqlite3.Row) -> tuple[int, int, str] | None:
            if self._stop_evt.is_set():
                return None
            mid = int(r["id"])
            src = takeout_root / r["rel_path"]
            if not src.exists():
                raise FileNotFoundError(f"Missing file: {src}")

            if r["media_type"] == "photo":
                needs_prev = r["mime_type"] not in ("image/jpeg", "image/png", "image/gif", "image/webp", "image/avif")
                t_file = thumb_path(data_dir, mid)
                p_file = preview_path(data_dir, mid)
                t_ok = t_file.exists() and t_file.stat().st_size > 0
                p_ok = (not needs_prev) or (p_file.exists() and p_file.stat().st_size > 0)
                if not (t_ok and p_ok):
                    generate_photo_thumb_and_preview(src, data_dir, mid, needs_preview=needs_prev)
                return (0, mid, r["rel_path"])

            t_file = thumb_path(data_dir, mid)
            if not (t_file.exists() and t_file.stat().st_size > 0):
                generate_video_poster(src, data_dir, mid, r["duration_ms"])
            sprite_done = int(r["sprite_ready"])
            if r["is_motion_companion"] == 0 and sprite_done == 0:
                sw = sprite_webp_path(data_dir, mid)
                sj = sprite_json_path(data_dir, mid)
                if not (sw.exists() and sw.stat().st_size > 0 and sj.exists() and sj.stat().st_size > 0):
                    generate_video_sprite(src, data_dir, mid, r["duration_ms"])
                sprite_done = 1
            return (sprite_done, mid, r["rel_path"])

        photo_workers = max(2, min(6, workers))
        video_workers = 3
        photo_iter = iter(photo_rows)
        video_iter = iter(video_rows)
        photo_in_flight = photo_workers * 2
        video_in_flight = video_workers * 2

        with (
            ThreadPoolExecutor(max_workers=photo_workers) as photo_pool,
            ThreadPoolExecutor(max_workers=video_workers) as video_pool,
        ):
            active: dict[Any, tuple[str, sqlite3.Row]] = {}
            photo_exhausted = False
            video_exhausted = False

            def _refill() -> None:
                nonlocal photo_exhausted, video_exhausted
                cur_p = sum(1 for k, _ in active.values() if k == "photo")
                while not photo_exhausted and cur_p < photo_in_flight:
                    try:
                        r = next(photo_iter)
                        active[photo_pool.submit(_process_one, r)] = ("photo", r)
                        cur_p += 1
                    except StopIteration:
                        photo_exhausted = True
                        break
                cur_v = sum(1 for k, _ in active.values() if k == "video")
                while not video_exhausted and cur_v < video_in_flight:
                    try:
                        r = next(video_iter)
                        active[video_pool.submit(_process_one, r)] = ("video", r)
                        cur_v += 1
                    except StopIteration:
                        video_exhausted = True
                        break

            _refill()
            while active:
                if self._wait_if_paused():
                    _flush_thumb_batch()
                    return
                done_futs, _ = wait(active.keys(), return_when=FIRST_COMPLETED)
                for fut in done_futs:
                    _, r = active.pop(fut)
                    done_count += 1
                    try:
                        res = fut.result()
                        if res is not None:
                            sprite_done, mid, rel = res
                            should_flush = False
                            with state_lock:
                                pending_updates.append((sprite_done, mid))
                                if len(pending_updates) >= 40:
                                    should_flush = True
                            if should_flush:
                                _flush_thumb_batch()
                            elapsed = max(0.01, time.monotonic() - t0)
                            self._update(processed=done_count, current_item=rel, items_per_sec=round(done_count / elapsed, 1))
                    except Exception as exc:
                        self._update(
                            processed=done_count,
                            errors=self._status["errors"] + 1,
                            last_error=f"{r['rel_path']}: {exc}",
                        )
                _refill()

        _flush_thumb_batch()

    def _load_sprite_frames(self, data_dir: Path, media_id: int, max_frames: int = 8) -> list[tuple[int, Image.Image]]:
        """Slice evenly spaced frames from an existing Stage 2 sprite sheet (~8ms, zero ffmpeg)."""
        s_webp = sprite_webp_path(data_dir, media_id)
        s_json = sprite_json_path(data_dir, media_id)
        if not (s_webp.exists() and s_json.exists()):
            return []
        try:
            meta = json.loads(s_json.read_text(encoding="utf-8"))
            count = int(meta.get("count") or 0)
            cols = max(1, int(meta.get("cols") or 8))
            fw = int(meta.get("frame_w") or 160)
            fh = int(meta.get("frame_h") or 90)
            ts_list = meta.get("timestamps_ms") or []
            if count <= 0:
                return []
            if count <= max_frames:
                indices = list(range(count))
            else:
                step = (count - 1) / max(1, max_frames - 1)
                indices = sorted({min(count - 1, int(round(i * step))) for i in range(max_frames)})
            frames: list[tuple[int, Image.Image]] = []
            with Image.open(s_webp) as sheet:
                rgb_sheet = sheet.convert("RGB")
                sw, sh = rgb_sheet.size
                for idx in indices:
                    col = idx % cols
                    row = idx // cols
                    x0 = col * fw
                    y0 = row * fh
                    if x0 + fw <= sw and y0 + fh <= sh:
                        tile = rgb_sheet.crop((x0, y0, x0 + fw, y0 + fh))
                        ts_ms = int(ts_list[idx]) if idx < len(ts_list) else idx * 1000
                        frames.append((ts_ms, tile))
            return frames
        except Exception:
            return []

    def _extract_video_keyframes(self, src_path: Path, duration_ms: int | None, max_frames: int = 4) -> list[tuple[int, Image.Image]]:
        """Sample up to max_frames PIL images using parallel fast input keyframe seeking."""
        import io
        dur_sec = max(1.0, (duration_ms or 4000) / 1000.0)
        count = min(max_frames, max(1, int(dur_sec // 2) + 1))
        span = max(0.5, dur_sec - 0.5)
        seek_times = [min(span, 0.2 + (i * span) / max(1, count)) for i in range(count)]

        def _fetch_one(t_sec: float) -> tuple[int, Image.Image] | None:
            cmd = [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-threads",
                "1",
                "-ss",
                f"{t_sec:.2f}",
                "-noaccurate_seek",
                "-i",
                str(src_path),
                "-frames:v",
                "1",
                "-vf",
                "scale='min(640,iw)':-2",
                "-f",
                "image2pipe",
                "-vcodec",
                "mjpeg",
                "-q:v",
                "3",
                "-",
            ]
            try:
                res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
            except subprocess.TimeoutExpired:
                return None
            if res.returncode == 0 and res.stdout:
                try:
                    with Image.open(io.BytesIO(res.stdout)) as im:
                        return (int(t_sec * 1000), im.convert("RGB"))
                except Exception:
                    return None
            return None

        if len(seek_times) <= 1:
            one = _fetch_one(seek_times[0]) if seek_times else None
            return [one] if one is not None else []

        frames: list[tuple[int, Image.Image]] = []
        with ThreadPoolExecutor(max_workers=min(4, len(seek_times))) as ex:
            for item in ex.map(_fetch_one, seek_times):
                if item is not None:
                    frames.append(item)
        return frames

    def _run_stage3_ai(
        self,
        takeout_root: Path,
        data_dir: Path,
        cfg: MeTubeConfig,
        limit: int | None = None,
    ) -> None:
        total_threads = max(1, cfg.ai_threads)
        ai_workers = 2 if total_threads >= 4 else 1
        threads_per_worker = max(1, total_threads // ai_workers)

        clip_emb = get_clip_embedder()
        clip_emb.configure_runtime(threads=threads_per_worker, pool_size=ai_workers)
        clip_store = get_clip_store()
        clip_store.configure(data_dir)

        face_emb = get_face_embedder()
        face_emb.configure_runtime(threads=threads_per_worker, pool_size=ai_workers)
        face_store = get_face_store()
        face_store.configure(data_dir)

        clip_ok = clip_emb.is_available(data_dir)
        face_ok = face_emb.is_available(data_dir)
        if not clip_ok and not face_ok:
            return

        conn = self._db.get_conn()
        sql = """
            SELECT id, rel_path, media_type, mime_type, duration_ms, is_motion_companion, clip_indexed, faces_indexed
            FROM media
            WHERE in_trash = 0 AND is_locked = 0 AND is_motion_companion = 0
              AND (clip_indexed = 0 OR faces_indexed = 0)
            ORDER BY taken_at DESC
        """
        if limit:
            sql += f" LIMIT {int(limit)}"
        rows = conn.execute(sql).fetchall()
        total = len(rows)
        self._update(stage="stage3_ai", total=total, processed=0, current_item="Running offline AI...")
        if total == 0:
            return
        t0 = time.monotonic()

        new_faces_added = 0
        done_count = 0
        pending_clip_entries: list[tuple[int, int, np.ndarray]] = []
        pending_face_entries: list[tuple[int, int, dict[str, Any]]] = []
        pending_flag_updates: list[tuple[int, int, int]] = []  # (clip_done, face_done, mid)

        face_vecs = face_store.get_vectors(data_dir) if face_ok else np.zeros((0, 512), dtype=np.float32)
        face_vec_count = len(face_vecs)
        existing_face_media: set[int] = {
            int(fr["media_id"])
            for fr in conn.execute("SELECT DISTINCT media_id, MAX(embedding_idx) AS max_idx FROM faces GROUP BY media_id").fetchall()
            if int(fr["max_idx"]) < face_vec_count
        } if face_ok else set()

        def _flush_ai_checkpoint() -> None:
            nonlocal new_faces_added
            if pending_clip_entries:
                clip_store.add_vectors(data_dir, pending_clip_entries)
            buffered_faces: list[tuple[int, int, dict[str, Any], int]] = []
            for m_id, frame_ms, det in pending_face_entries:
                emb_idx = face_store.append_embedding(data_dir, det["embedding"])
                buffered_faces.append((m_id, frame_ms, det, emb_idx))

            # Persist numpy vector stores atomically BEFORE committing SQLite rows/flags
            clip_store.save()
            face_store.save()

            if buffered_faces or pending_flag_updates:
                with self._db.write_tx() as wconn:
                    for m_id, frame_ms, det, emb_idx in buffered_faces:
                        cur = wconn.execute(
                            """
                            INSERT INTO faces (media_id, frame_ms, bbox_x, bbox_y, bbox_w, bbox_h, det_score, embedding_idx)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                m_id,
                                frame_ms,
                                det["bbox_x"],
                                det["bbox_y"],
                                det["bbox_w"],
                                det["bbox_h"],
                                det["det_score"],
                                emb_idx,
                            ),
                        )
                        fid = int(cur.lastrowid)
                        save_face_crop(data_dir, fid, det["crop"])
                        existing_face_media.add(m_id)
                        new_faces_added += 1
                    for c_done, f_done, m_id in pending_flag_updates:
                        wconn.execute(
                            """
                            UPDATE media
                            SET clip_indexed = CASE WHEN ? THEN 1 ELSE clip_indexed END,
                                faces_indexed = CASE WHEN ? THEN 1 ELSE faces_indexed END
                            WHERE id = ?
                            """,
                            (c_done, f_done, m_id),
                        )
            pending_clip_entries.clear()
            pending_face_entries.clear()
            pending_flag_updates.clear()

        def _decode_item(r: sqlite3.Row, need_clip: bool, need_faces: bool) -> Any:
            mid = int(r["id"])
            src = takeout_root / r["rel_path"]
            if r["media_type"] == "photo":
                p_file = preview_path(data_dir, mid)
                t_file = thumb_path(data_dir, mid)
                if need_faces:
                    img_src = p_file if p_file.exists() else src
                    with _open_image_best(img_src, draft_size=(800, 800)) as im:
                        im.thumbnail((800, 800), Image.Resampling.BILINEAR)
                        rgb = np.asarray(im)
                        return ("photo", im.copy(), rgb)
                img_src = t_file if t_file.exists() else src
                with _open_image_best(img_src, draft_size=(400, 400)) as im:
                    return ("photo", im.copy(), None)

            # Video decoding path
            if need_faces:
                max_f = 6 if (r["duration_ms"] or 0) > 60_000 else 4
                frames = self._extract_video_keyframes(src, r["duration_ms"], max_frames=max_f)
                if not frames:
                    frames = self._load_sprite_frames(data_dir, mid, max_frames=6)
            else:
                frames = self._load_sprite_frames(data_dir, mid, max_frames=8)
                if not frames:
                    frames = self._extract_video_keyframes(src, r["duration_ms"], max_frames=4)
            if not frames:
                t_file = thumb_path(data_dir, mid)
                if t_file.exists():
                    with Image.open(t_file) as im:
                        frames = [(0, im.convert("RGB"))]
            return ("video", frames)

        def _infer_item(
            r: sqlite3.Row,
            want_clip: bool,
            want_faces: bool,
            need_clip: bool,
            need_faces: bool,
            decoded: Any,
        ) -> tuple[int, str, bool, bool, list[tuple[int, int, np.ndarray]], list[tuple[int, int, dict[str, Any]]]]:
            mid = int(r["id"])
            clip_out: list[tuple[int, int, np.ndarray]] = []
            face_out: list[tuple[int, int, dict[str, Any]]] = []

            if decoded[0] == "photo":
                _, im, rgb = decoded
                if need_clip:
                    vec = clip_emb.encode_images(data_dir, [im])[0]
                    clip_out.append((mid, 0, vec))
                if need_faces and rgb is not None:
                    for det in face_emb.detect_and_embed(data_dir, rgb):
                        face_out.append((mid, 0, det))
            else:
                _, frames = decoded
                if frames:
                    if need_clip:
                        vecs = clip_emb.encode_images(data_dir, [f[1] for f in frames])
                        for i in range(len(frames)):
                            clip_out.append((mid, frames[i][0], vecs[i]))
                    if need_faces:
                        step = max(1, len(frames) // 4)
                        for fms, fim in frames[::step][:4]:
                            rgb = np.asarray(fim)
                            for det in face_emb.detect_and_embed(data_dir, rgb):
                                face_out.append((mid, fms, det))
            return (mid, r["rel_path"], want_clip, want_faces, clip_out, face_out)

        CHECKPOINT_EVERY = 200
        MAX_IO_IN_FLIGHT = 8
        MAX_AI_IN_FLIGHT = ai_workers * 2

        row_iter = iter(rows)
        rows_exhausted = False
        io_active: dict[Future[Any], tuple[sqlite3.Row, bool, bool, bool, bool]] = {}
        ai_active: dict[Future[Any], sqlite3.Row] = {}

        def _maybe_checkpoint(force: bool = False) -> None:
            total_pending = len(pending_flag_updates)
            if force or total_pending >= CHECKPOINT_EVERY or len(pending_face_entries) >= 300:
                _flush_ai_checkpoint()

        with (
            ThreadPoolExecutor(max_workers=4) as io_pool,
            ThreadPoolExecutor(max_workers=ai_workers) as ai_pool,
        ):
            def _refill_io() -> None:
                nonlocal rows_exhausted, done_count
                while (
                    not rows_exhausted
                    and len(io_active) < MAX_IO_IN_FLIGHT
                    and (len(io_active) + len(ai_active)) < (MAX_IO_IN_FLIGHT + MAX_AI_IN_FLIGHT)
                ):
                    try:
                        r = next(row_iter)
                    except StopIteration:
                        rows_exhausted = True
                        break

                    mid = int(r["id"])
                    src = takeout_root / r["rel_path"]
                    if not src.exists():
                        done_count += 1
                        continue

                    want_clip = clip_ok and r["clip_indexed"] == 0
                    want_faces = face_ok and r["faces_indexed"] == 0
                    reused_clip = want_clip and clip_store.has_media(data_dir, mid)
                    reused_faces = want_faces and (mid in existing_face_media)
                    need_clip = want_clip and not reused_clip
                    need_faces = want_faces and not reused_faces

                    if not need_clip and not need_faces:
                        done_count += 1
                        if reused_clip or reused_faces:
                            pending_flag_updates.append((1 if reused_clip else 0, 1 if reused_faces else 0, mid))
                            _maybe_checkpoint(force=False)
                        elapsed = max(0.01, time.monotonic() - t0)
                        self._update(processed=done_count, current_item=r["rel_path"], items_per_sec=round(done_count / elapsed, 1))
                        continue

                    fut = io_pool.submit(_decode_item, r, need_clip, need_faces)
                    io_active[fut] = (r, want_clip, want_faces, need_clip, need_faces)

            _refill_io()
            while io_active or ai_active:
                if self._wait_if_paused():
                    for fut in list(io_active):
                        fut.cancel()
                    for fut in list(ai_active):
                        fut.cancel()
                    _maybe_checkpoint(force=True)
                    return

                wait_set = list(io_active.keys()) + list(ai_active.keys())
                done_futs, _ = wait(wait_set, return_when=FIRST_COMPLETED)
                for fut in done_futs:
                    if fut in io_active:
                        r, want_clip, want_faces, need_clip, need_faces = io_active.pop(fut)
                        try:
                            decoded = fut.result()
                            afut = ai_pool.submit(_infer_item, r, want_clip, want_faces, need_clip, need_faces, decoded)
                            ai_active[afut] = r
                        except Exception as exc:
                            done_count += 1
                            self._update(
                                processed=done_count,
                                errors=self._status["errors"] + 1,
                                last_error=f"AI {r['rel_path']}: {exc}",
                            )
                    elif fut in ai_active:
                        r = ai_active.pop(fut)
                        done_count += 1
                        try:
                            mid, rel_path, want_clip, want_faces, clip_out, face_out = fut.result()
                            pending_clip_entries.extend(clip_out)
                            pending_face_entries.extend(face_out)
                            pending_flag_updates.append((1 if want_clip else 0, 1 if want_faces else 0, mid))
                            _maybe_checkpoint(force=False)
                            elapsed = max(0.01, time.monotonic() - t0)
                            self._update(
                                processed=done_count,
                                current_item=rel_path,
                                items_per_sec=round(done_count / elapsed, 1),
                            )
                        except Exception as exc:
                            self._update(
                                processed=done_count,
                                errors=self._status["errors"] + 1,
                                last_error=f"AI {r['rel_path']}: {exc}",
                            )
                _refill_io()

        _flush_ai_checkpoint()
        if new_faces_added > 0 and face_ok:
            self._update(current_item="Clustering faces...")
            with self._db.write_tx() as wconn:
                recluster_faces(wconn, face_store.get_vectors(data_dir))


_pipeline = IndexPipeline()


def get_pipeline() -> IndexPipeline:
    return _pipeline
