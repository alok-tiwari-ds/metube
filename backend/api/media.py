"""Media serving (thumbnails, previews, HTTP 206 video streaming, sprites, face crops) & non-destructive edits."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from backend.api.deps import require_connected, serialize_media_item
from backend.db.database import get_db_manager, rebuild_fts_for_media
from backend.indexer.thumbnails import (
    face_crop_path,
    generate_photo_thumb_and_preview,
    generate_video_poster,
    generate_video_sprite,
    preview_path,
    sprite_json_path,
    sprite_webp_path,
    thumb_path,
)
from backend.media.streamer import resolve_takeout_file, stream_file_range
from backend.media.transcoder import ensure_transcoded_mp4

router = APIRouter(prefix="/api/media", tags=["media"])


class MediaEditRequest(BaseModel):
    custom_title: str | None = None
    custom_description: str | None = None
    is_favorite: bool | None = None
    is_hidden: bool | None = None
    is_archived: bool | None = None
    in_trash: bool | None = None
    tags: list[str] | None = None


def _get_media_row(conn: sqlite3.Connection, media_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Media item not found")
    return row


@router.get("/{media_id}/thumb")
def get_thumb(media_id: int) -> FileResponse:
    _, conn, takeout_root, data_dir = require_connected()
    row = _get_media_row(conn, media_id)
    t_file = thumb_path(data_dir, media_id)
    if not t_file.exists():
        src = resolve_takeout_file(takeout_root, row["rel_path"])
        if row["media_type"] == "photo":
            needs_prev = row["mime_type"] not in ("image/jpeg", "image/png", "image/gif", "image/webp", "image/avif")
            generate_photo_thumb_and_preview(src, data_dir, media_id, needs_preview=needs_prev)
        else:
            generate_video_poster(src, data_dir, media_id, row["duration_ms"])
        with get_db_manager().write_tx() as wconn:
            wconn.execute("UPDATE media SET thumb_ready = 1 WHERE id = ?", (media_id,))
    return FileResponse(
        t_file,
        media_type="image/webp",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/{media_id}/preview")
async def get_preview(media_id: int, request: Request):
    _, conn, takeout_root, data_dir = require_connected()
    row = _get_media_row(conn, media_id)
    if row["media_type"] != "photo":
        return get_thumb(media_id)
    src = resolve_takeout_file(takeout_root, row["rel_path"])
    native_mimes = ("image/jpeg", "image/png", "image/gif", "image/webp", "image/avif")
    if row["mime_type"] in native_mimes and int(row["file_size"]) <= 18 * 1024 * 1024:
        return await stream_file_range(src, request, row["mime_type"], cache_control="public, max-age=86400")

    p_file = preview_path(data_dir, media_id)
    if not p_file.exists():
        generate_photo_thumb_and_preview(src, data_dir, media_id, needs_preview=True)
    return FileResponse(p_file, media_type="image/webp", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/{media_id}/original")
async def get_original(media_id: int, request: Request):
    _, conn, takeout_root, _ = require_connected()
    row = _get_media_row(conn, media_id)
    src = resolve_takeout_file(takeout_root, row["rel_path"])
    return await stream_file_range(src, request, row["mime_type"], cache_control="private, max-age=3600")


@router.get("/{media_id}/stream")
async def stream_video(media_id: int, request: Request):
    cfg, conn, takeout_root, data_dir = require_connected()
    row = _get_media_row(conn, media_id)
    if row["media_type"] != "video":
        raise HTTPException(status_code=400, detail="Media item is not a video")
    src = resolve_takeout_file(takeout_root, row["rel_path"])

    if int(row["browser_playable"]) == 1:
        mime = "video/mp4" if row["mime_type"] == "video/quicktime" else row["mime_type"]
        return await stream_file_range(src, request, mime, cache_control="private, max-age=3600")

    transcoded = ensure_transcoded_mp4(
        src,
        data_dir,
        row["fingerprint"],
        max_cache_gb=cfg.transcode_cache_max_gb,
    )
    return await stream_file_range(transcoded, request, "video/mp4", cache_control="private, max-age=3600")


@router.get("/{media_id}/sprite.webp")
def get_sprite_webp(media_id: int) -> FileResponse:
    _, conn, takeout_root, data_dir = require_connected()
    row = _get_media_row(conn, media_id)
    if row["media_type"] != "video":
        raise HTTPException(status_code=400, detail="Not a video")
    s_webp = sprite_webp_path(data_dir, media_id)
    if not s_webp.exists():
        src = resolve_takeout_file(takeout_root, row["rel_path"])
        generate_video_sprite(src, data_dir, media_id, row["duration_ms"])
        with get_db_manager().write_tx() as wconn:
            wconn.execute("UPDATE media SET sprite_ready = 1 WHERE id = ?", (media_id,))
    return FileResponse(s_webp, media_type="image/webp", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/{media_id}/sprite.json")
def get_sprite_json(media_id: int) -> JSONResponse:
    _, conn, takeout_root, data_dir = require_connected()
    row = _get_media_row(conn, media_id)
    if row["media_type"] != "video":
        raise HTTPException(status_code=400, detail="Not a video")
    s_json = sprite_json_path(data_dir, media_id)
    if not s_json.exists():
        src = resolve_takeout_file(takeout_root, row["rel_path"])
        generate_video_sprite(src, data_dir, media_id, row["duration_ms"])
        with get_db_manager().write_tx() as wconn:
            wconn.execute("UPDATE media SET sprite_ready = 1 WHERE id = ?", (media_id,))
    data = json.loads(s_json.read_text(encoding="utf-8"))
    return JSONResponse(data, headers={"Cache-Control": "public, max-age=86400"})


@router.get("/face/{face_id}")
def get_face_crop(face_id: int) -> FileResponse:
    _, _, _, data_dir = require_connected()
    p = face_crop_path(data_dir, face_id)
    if not p.exists():
        raise HTTPException(status_code=404, detail="Face crop not found")
    return FileResponse(p, media_type="image/webp", headers={"Cache-Control": "public, max-age=86400"})


@router.patch("/{media_id}")
def edit_media_metadata(media_id: int, payload: MediaEditRequest) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    _get_media_row(conn, media_id)
    fields = payload.model_fields_set

    with get_db_manager().write_tx() as wconn:
        updates: list[str] = []
        params: list[Any] = []
        if "custom_title" in fields:
            updates.append("custom_title = ?")
            val = payload.custom_title.strip() if payload.custom_title else None
            params.append(val or None)
        if "custom_description" in fields:
            updates.append("custom_description = ?")
            params.append(payload.custom_description)
        if "is_favorite" in fields and payload.is_favorite is not None:
            updates.append("is_favorite = ?")
            params.append(1 if payload.is_favorite else 0)
        if "is_hidden" in fields and payload.is_hidden is not None:
            updates.append("is_hidden = ?")
            params.append(1 if payload.is_hidden else 0)
        if "is_archived" in fields and payload.is_archived is not None:
            updates.append("is_archived = ?")
            params.append(1 if payload.is_archived else 0)
        if "in_trash" in fields and payload.in_trash is not None:
            updates.append("in_trash = ?")
            params.append(1 if payload.in_trash else 0)
            if "is_hidden" not in fields:
                updates.append("is_hidden = ?")
                params.append(1 if payload.in_trash else 0)

        if updates:
            params.append(media_id)
            wconn.execute(f"UPDATE media SET {', '.join(updates)} WHERE id = ?", params)

        if "tags" in fields and payload.tags is not None:
            wconn.execute("DELETE FROM media_tags WHERE media_id = ?", (media_id,))
            clean_tags = sorted({t.strip() for t in payload.tags if t.strip()})
            for t in clean_tags:
                wconn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (t,))
                tag_id = int(wconn.execute("SELECT id FROM tags WHERE name = ?", (t,)).fetchone()[0])
                wconn.execute(
                    "INSERT OR IGNORE INTO media_tags (media_id, tag_id) VALUES (?, ?)",
                    (media_id, tag_id),
                )

        rebuild_fts_for_media(wconn, media_id)

    updated = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    tags = [
        r[0]
        for r in conn.execute(
            "SELECT t.name FROM tags t JOIN media_tags mt ON mt.tag_id = t.id WHERE mt.media_id = ? ORDER BY t.name",
            (media_id,),
        ).fetchall()
    ]
    item = serialize_media_item(updated)
    item["tags"] = tags
    return {"item": item}
