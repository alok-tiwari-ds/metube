"""Shared API dependencies, drive guard, and serializers."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from backend.config import MeTubeConfig, check_drive_status, infer_mount_point, load_config
from backend.db.database import DatabaseManager, DatabaseNotReadyError, get_db_manager

_manual_disconnect = False


def is_manually_disconnected() -> bool:
    return _manual_disconnect


def set_manually_disconnected(flag: bool) -> None:
    global _manual_disconnect
    _manual_disconnect = flag


def sync_db_with_config() -> tuple[MeTubeConfig, dict[str, Any]]:
    cfg = load_config()
    status = check_drive_status(cfg, disconnected_manually=_manual_disconnect)
    db = get_db_manager()
    if status["connected"] and cfg.data_dir:
        if db.is_disconnected or db.data_dir != Path(cfg.data_dir):
            db.configure(cfg.data_dir, disconnected=False)
    else:
        db.configure(cfg.data_dir, disconnected=True)
    return cfg, status


def require_connected() -> tuple[MeTubeConfig, sqlite3.Connection, Path, Path]:
    cfg, status = sync_db_with_config()
    if not status["connected"] or not cfg.takeout_path or not cfg.data_dir:
        raise HTTPException(
            status_code=503,
            detail={"error": "drive_disconnected", "drive_status": status},
        )
    db = get_db_manager()
    try:
        conn = db.get_conn()
    except DatabaseNotReadyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"error": "drive_disconnected", "message": str(exc)},
        ) from exc
    return cfg, conn, Path(cfg.takeout_path), Path(cfg.data_dir)


def smart_display_title(row: sqlite3.Row, album_title: str | None = None) -> str:
    """Human-friendly title fallback for Local YouTube & Photos."""
    if row["custom_title"] and str(row["custom_title"]).strip():
        return str(row["custom_title"]).strip()
    dt = datetime.fromtimestamp(int(row["taken_at"]), tz=timezone.utc)
    date_label = dt.strftime("%b %d, %Y")
    if album_title:
        return f"{album_title} — {date_label}"
    if row["location_city"]:
        return f"{row['location_city']} — {date_label}"
    if row["orig_description"] and str(row["orig_description"]).strip():
        desc = str(row["orig_description"]).strip().splitlines()[0]
        return desc[:72] + ("…" if len(desc) > 72 else "")
    stem = Path(row["orig_filename"]).stem
    return f"{stem} ({date_label})"


def serialize_media_item(row: sqlite3.Row, album_title: str | None = None) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "media_type": row["media_type"],
        "mime_type": row["mime_type"],
        "orig_filename": row["orig_filename"],
        "title": smart_display_title(row, album_title),
        "custom_title": row["custom_title"],
        "description": row["custom_description"] if row["custom_description"] is not None else (row["orig_description"] or ""),
        "orig_description": row["orig_description"] or "",
        "custom_description": row["custom_description"],
        "width": row["width"],
        "height": row["height"],
        "duration_ms": row["duration_ms"],
        "fps": row["fps"],
        "video_codec": row["video_codec"],
        "audio_codec": row["audio_codec"],
        "browser_playable": bool(row["browser_playable"]),
        "is_motion_companion": bool(row["is_motion_companion"]),
        "motion_video_id": row["motion_video_id"],
        "taken_at": int(row["taken_at"]),
        "taken_year": int(row["taken_year"]),
        "taken_month": int(row["taken_month"]),
        "taken_day": int(row["taken_day"]),
        "camera_make": row["camera_make"],
        "camera_model": row["camera_model"],
        "lat": row["lat"],
        "lng": row["lng"],
        "location_city": row["location_city"],
        "location_region": row["location_region"],
        "location_country": row["location_country"],
        "is_favorite": bool(row["is_favorite"]),
        "is_hidden": bool(row["is_hidden"]),
        "is_archived": bool(row["is_archived"]),
        "in_trash": bool(row["in_trash"]),
        "is_locked": bool(row["is_locked"]),
        "thumb_ready": bool(row["thumb_ready"]),
        "sprite_ready": bool(row["sprite_ready"]),
        "thumb_url": f"/api/media/{row['id']}/thumb",
        "preview_url": f"/api/media/{row['id']}/preview",
        "stream_url": f"/api/media/{row['id']}/stream",
    }
