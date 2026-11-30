"""Local Google Photos API endpoints: Timeline, Lightbox details, Memories, Albums, Explore."""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.api.deps import require_connected, serialize_media_item
from backend.db.database import get_db_manager, rebuild_fts_for_media

router = APIRouter(prefix="/api/photos", tags=["photos"])


class AlbumCreate(BaseModel):
    title: str
    description: str = ""
    media_ids: list[int] = []


class AlbumPatch(BaseModel):
    title: str | None = None
    description: str | None = None
    cover_media_id: int | None = None


class AlbumItemsAdd(BaseModel):
    media_ids: list[int]


def _build_photos_where(
    *,
    view: str = "timeline",
    year: int | None = None,
    month: int | None = None,
    album_id: int | None = None,
    person_id: int | None = None,
    favorite: bool | None = None,
    media_type: str | None = None,
    city: str | None = None,
    country: str | None = None,
) -> tuple[str, list[Any], str]:
    clauses: list[str] = ["m.is_motion_companion = 0"]
    params: list[Any] = []
    joins = ""

    if view == "trash":
        clauses.append("m.in_trash = 1")
    elif view == "locked":
        clauses.append("m.is_locked = 1 AND m.in_trash = 0")
    elif view == "archive":
        clauses.append("m.is_archived = 1 AND m.in_trash = 0 AND m.is_locked = 0 AND m.is_hidden = 0")
    else:
        clauses.append("m.in_trash = 0 AND m.is_locked = 0 AND m.is_hidden = 0")
        if view == "timeline" and album_id is None and person_id is None and not favorite:
            clauses.append("m.is_archived = 0")

    if year is not None:
        clauses.append("m.taken_year = ?")
        params.append(year)
    if month is not None:
        clauses.append("m.taken_month = ?")
        params.append(month)
    if favorite:
        clauses.append("m.is_favorite = 1")
    if media_type in ("photo", "video"):
        clauses.append("m.media_type = ?")
        params.append(media_type)
    if city:
        clauses.append("m.location_city = ?")
        params.append(city)
    if country:
        clauses.append("m.location_country = ?")
        params.append(country)
    if album_id is not None:
        joins += " JOIN album_media am ON am.media_id = m.id"
        clauses.append("am.album_id = ?")
        params.append(album_id)
    if person_id is not None:
        joins += " JOIN faces fc ON fc.media_id = m.id"
        clauses.append("fc.person_id = ?")
        params.append(person_id)

    return joins, params, " AND ".join(clauses)


@router.get("/timeline/buckets")
def get_timeline_buckets(
    view: str = "timeline",
    media_type: str | None = None,
    favorite: bool | None = None,
) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    joins, params, where_sql = _build_photos_where(view=view, media_type=media_type, favorite=favorite)
    rows = conn.execute(
        f"""
        SELECT m.taken_year AS year, m.taken_month AS month, COUNT(DISTINCT m.id) AS count
        FROM media m {joins}
        WHERE {where_sql}
        GROUP BY m.taken_year, m.taken_month
        ORDER BY m.taken_year DESC, m.taken_month DESC
        """,
        params,
    ).fetchall()

    buckets = []
    offset = 0
    for r in rows:
        cnt = int(r["count"])
        buckets.append(
            {
                "year": int(r["year"]),
                "month": int(r["month"]),
                "count": cnt,
                "start_offset": offset,
            }
        )
        offset += cnt
    return {"total": offset, "buckets": buckets}


@router.get("/items")
def list_photo_items(
    offset: int = Query(0, ge=0),
    limit: int = Query(120, ge=1, le=500),
    view: str = "timeline",
    year: int | None = None,
    month: int | None = None,
    album_id: int | None = None,
    person_id: int | None = None,
    favorite: bool | None = None,
    media_type: str | None = None,
    city: str | None = None,
    country: str | None = None,
) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    joins, params, where_sql = _build_photos_where(
        view=view,
        year=year,
        month=month,
        album_id=album_id,
        person_id=person_id,
        favorite=favorite,
        media_type=media_type,
        city=city,
        country=country,
    )
    total = int(
        conn.execute(f"SELECT COUNT(DISTINCT m.id) FROM media m {joins} WHERE {where_sql}", params).fetchone()[0]
    )
    rows = conn.execute(
        f"""
        SELECT DISTINCT m.*
        FROM media m {joins}
        WHERE {where_sql}
        ORDER BY m.taken_at DESC, m.id DESC
        LIMIT ? OFFSET ?
        """,
        [*params, limit, offset],
    ).fetchall()
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "items": [serialize_media_item(r) for r in rows],
    }


@router.get("/items/{media_id}")
def get_photo_detail(media_id: int) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    row = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Media not found")

    albums = [
        dict(r)
        for r in conn.execute(
            """
            SELECT a.id, a.title, a.source
            FROM albums a JOIN album_media am ON am.album_id = a.id
            WHERE am.media_id = ?
            ORDER BY a.title
            """,
            (media_id,),
        ).fetchall()
    ]
    tags = [
        r[0]
        for r in conn.execute(
            "SELECT t.name FROM tags t JOIN media_tags mt ON mt.tag_id = t.id WHERE mt.media_id = ? ORDER BY t.name",
            (media_id,),
        ).fetchall()
    ]
    faces = [
        {
            "face_id": int(r["id"]),
            "person_id": r["person_id"],
            "person_name": r["person_name"],
            "bbox_x": r["bbox_x"],
            "bbox_y": r["bbox_y"],
            "bbox_w": r["bbox_w"],
            "bbox_h": r["bbox_h"],
            "crop_url": f"/api/media/face/{r['id']}",
        }
        for r in conn.execute(
            """
            SELECT f.id, f.person_id, f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h, p.name AS person_name
            FROM faces f
            LEFT JOIN people p ON p.id = f.person_id
            WHERE f.media_id = ? AND (p.is_hidden IS NULL OR p.is_hidden = 0)
            ORDER BY f.bbox_x ASC
            """,
            (media_id,),
        ).fetchall()
    ]

    item = serialize_media_item(row, albums[0]["title"] if albums else None)
    item["albums"] = albums
    item["tags"] = tags
    item["faces"] = faces
    item["rel_path"] = row["rel_path"]
    item["file_size"] = int(row["file_size"])
    if row["motion_video_id"]:
        item["motion_stream_url"] = f"/api/media/{row['motion_video_id']}/stream"
    return {"item": item}


@router.get("/memories")
def get_on_this_day_memories() -> dict[str, Any]:
    """Return 'On This Day' highlights across previous years (with ±2 day window if sparse)."""
    _, conn, _, _ = require_connected()
    now_dt = datetime.now(timezone.utc)
    cur_year, month, day = now_dt.year, now_dt.month, now_dt.day

    rows = conn.execute(
        """
        SELECT * FROM media
        WHERE in_trash = 0 AND is_locked = 0 AND is_hidden = 0 AND is_archived = 0
          AND is_motion_companion = 0
          AND taken_year < ?
          AND taken_month = ?
          AND ABS(taken_day - ?) <= 1
        ORDER BY taken_year DESC, is_favorite DESC, taken_at ASC
        LIMIT 60
        """,
        (cur_year, month, day),
    ).fetchall()

    by_year: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        yr = int(r["taken_year"])
        lst = by_year.setdefault(yr, [])
        if len(lst) < 8:
            lst.append(serialize_media_item(r))

    memories = [
        {"year": yr, "years_ago": cur_year - yr, "items": items}
        for yr, items in sorted(by_year.items(), reverse=True)
    ]
    return {"memories": memories}


@router.get("/albums")
def list_albums() -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    rows = conn.execute(
        """
        SELECT a.*,
               COUNT(CASE WHEN m.in_trash = 0 AND m.is_hidden = 0 AND m.is_motion_companion = 0 THEN 1 END) AS item_count,
               COALESCE(a.cover_media_id, MIN(CASE WHEN m.in_trash = 0 AND m.is_hidden = 0 THEN m.id END)) AS effective_cover_id,
               MAX(m.taken_at) AS latest_taken_at
        FROM albums a
        LEFT JOIN album_media am ON am.album_id = a.id
        LEFT JOIN media m ON m.id = am.media_id
        GROUP BY a.id
        ORDER BY COALESCE(latest_taken_at, a.created_at) DESC, a.title ASC
        """
    ).fetchall()
    albums = [
        {
            "id": int(r["id"]),
            "title": r["title"],
            "description": r["description"] or "",
            "source": r["source"],
            "item_count": int(r["item_count"] or 0),
            "cover_media_id": r["effective_cover_id"],
            "cover_url": f"/api/media/{r['effective_cover_id']}/thumb" if r["effective_cover_id"] else None,
            "latest_taken_at": r["latest_taken_at"],
        }
        for r in rows
    ]
    return {"albums": albums}


@router.post("/albums")
def create_album(payload: AlbumCreate) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Album title is required")
    now = int(time.time())
    cover = payload.media_ids[0] if payload.media_ids else None
    with get_db_manager().write_tx() as wconn:
        cur = wconn.execute(
            "INSERT INTO albums (title, description, source, cover_media_id, created_at) VALUES (?, ?, 'custom', ?, ?)",
            (title, payload.description.strip(), cover, now),
        )
        alb_id = int(cur.lastrowid)
        for idx, mid in enumerate(payload.media_ids):
            wconn.execute(
                "INSERT OR IGNORE INTO album_media (album_id, media_id, sort_order) VALUES (?, ?, ?)",
                (alb_id, mid, idx),
            )
            rebuild_fts_for_media(wconn, mid)
    return get_album_detail(alb_id)


@router.get("/albums/{album_id}")
def get_album_detail(album_id: int) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    alb = conn.execute("SELECT * FROM albums WHERE id = ?", (album_id,)).fetchone()
    if not alb:
        raise HTTPException(status_code=404, detail="Album not found")
    rows = conn.execute(
        """
        SELECT m.*
        FROM media m
        JOIN album_media am ON am.media_id = m.id
        WHERE am.album_id = ? AND m.in_trash = 0 AND m.is_hidden = 0 AND m.is_motion_companion = 0
        ORDER BY m.taken_at ASC, m.id ASC
        """,
        (album_id,),
    ).fetchall()
    return {
        "album": {
            "id": int(alb["id"]),
            "title": alb["title"],
            "description": alb["description"] or "",
            "source": alb["source"],
            "cover_media_id": alb["cover_media_id"],
            "item_count": len(rows),
        },
        "items": [serialize_media_item(r, alb["title"]) for r in rows],
    }


@router.patch("/albums/{album_id}")
def patch_album(album_id: int, payload: AlbumPatch) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    if not conn.execute("SELECT id FROM albums WHERE id = ?", (album_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Album not found")
    with get_db_manager().write_tx() as wconn:
        if payload.title is not None and payload.title.strip():
            wconn.execute("UPDATE albums SET title = ? WHERE id = ?", (payload.title.strip(), album_id))
        if payload.description is not None:
            wconn.execute("UPDATE albums SET description = ? WHERE id = ?", (payload.description, album_id))
        if payload.cover_media_id is not None:
            wconn.execute("UPDATE albums SET cover_media_id = ? WHERE id = ?", (payload.cover_media_id, album_id))
        mids = [r[0] for r in wconn.execute("SELECT media_id FROM album_media WHERE album_id = ?", (album_id,)).fetchall()]
        for mid in mids:
            rebuild_fts_for_media(wconn, mid)
    return get_album_detail(album_id)


@router.post("/albums/{album_id}/items")
def add_items_to_album(album_id: int, payload: AlbumItemsAdd) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    if not conn.execute("SELECT id FROM albums WHERE id = ?", (album_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Album not found")
    with get_db_manager().write_tx() as wconn:
        for mid in payload.media_ids:
            wconn.execute("INSERT OR IGNORE INTO album_media (album_id, media_id, sort_order) VALUES (?, ?, 0)", (album_id, mid))
            wconn.execute("UPDATE albums SET cover_media_id = COALESCE(cover_media_id, ?) WHERE id = ?", (mid, album_id))
            rebuild_fts_for_media(wconn, mid)
    return get_album_detail(album_id)


@router.delete("/albums/{album_id}/items/{media_id}")
def remove_item_from_album(album_id: int, media_id: int) -> dict[str, Any]:
    _, _, _, _ = require_connected()
    with get_db_manager().write_tx() as wconn:
        wconn.execute("DELETE FROM album_media WHERE album_id = ? AND media_id = ?", (album_id, media_id))
        rebuild_fts_for_media(wconn, media_id)
    return {"ok": True}


@router.get("/explore/places")
def explore_places() -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    rows = conn.execute(
        """
        SELECT location_city AS city, location_country AS country, COUNT(*) AS count, MAX(id) AS cover_id
        FROM media
        WHERE in_trash = 0 AND is_locked = 0 AND is_hidden = 0 AND is_motion_companion = 0
          AND location_city IS NOT NULL
        GROUP BY location_city, location_country
        ORDER BY count DESC
        LIMIT 80
        """
    ).fetchall()
    return {
        "places": [
            {
                "city": r["city"],
                "country": r["country"],
                "count": int(r["count"]),
                "cover_url": f"/api/media/{r['cover_id']}/thumb",
            }
            for r in rows
        ]
    }


@router.get("/explore/years")
def explore_years() -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    rows = conn.execute(
        """
        SELECT taken_year AS year,
               COUNT(*) AS count,
               SUM(CASE WHEN media_type = 'video' THEN 1 ELSE 0 END) AS video_count,
               MAX(id) AS cover_id
        FROM media
        WHERE in_trash = 0 AND is_locked = 0 AND is_hidden = 0 AND is_motion_companion = 0
        GROUP BY taken_year
        ORDER BY taken_year DESC
        """
    ).fetchall()
    return {
        "years": [
            {
                "year": int(r["year"]),
                "count": int(r["count"]),
                "video_count": int(r["video_count"]),
                "cover_url": f"/api/media/{r['cover_id']}/thumb",
            }
            for r in rows
        ]
    }
