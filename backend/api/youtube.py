"""Local YouTube API endpoints (Strictly No Shorts): Home feed, Watch page, Up Next, History, Playlists."""
from __future__ import annotations

import sqlite3
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.api.deps import require_connected, serialize_media_item
from backend.db.database import get_db_manager
from backend.indexer.ai_clip import get_clip_store

router = APIRouter(prefix="/api/youtube", tags=["youtube"])


class WatchProgressPayload(BaseModel):
    position_ms: int
    completed: bool = False


class PlaylistCreate(BaseModel):
    title: str
    description: str = ""
    media_ids: list[int] = []


class PlaylistPatch(BaseModel):
    title: str | None = None
    description: str | None = None


class PlaylistAddItem(BaseModel):
    media_id: int


def _youtube_base_where(cfg: Any) -> tuple[str, list[Any]]:
    clauses = [
        "m.media_type = 'video'",
        "m.in_trash = 0",
        "m.is_locked = 0",
        "m.is_hidden = 0",
    ]
    params: list[Any] = []
    if cfg.hide_motion_photos_in_youtube:
        clauses.append("m.is_motion_companion = 0")
    min_ms = int(cfg.min_youtube_duration_sec * 1000)
    if min_ms > 0:
        clauses.append("COALESCE(m.duration_ms, 0) >= ?")
        params.append(min_ms)
    return " AND ".join(clauses), params


def _enrich_video_cards(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    if not rows:
        return []
    mids = [int(r["id"]) for r in rows]
    ph = ",".join("?" * len(mids))

    # Album lookup (first album per video)
    alb_map: dict[int, dict[str, Any]] = {}
    for ar in conn.execute(
        f"""
        SELECT am.media_id, a.id AS album_id, a.title
        FROM album_media am JOIN albums a ON a.id = am.album_id
        WHERE am.media_id IN ({ph})
        ORDER BY a.source = 'takeout' DESC, a.id ASC
        """,
        mids,
    ).fetchall():
        alb_map.setdefault(int(ar["media_id"]), {"id": int(ar["album_id"]), "title": ar["title"]})

    # Watch history lookup
    hist_map: dict[int, sqlite3.Row] = {
        int(hr["media_id"]): hr
        for hr in conn.execute(f"SELECT * FROM watch_history WHERE media_id IN ({ph})", mids).fetchall()
    }

    # Watch later & liked sets
    wl_ids = {
        int(r[0])
        for r in conn.execute(
            f"""
            SELECT pi.media_id FROM playlist_items pi
            JOIN playlists p ON p.id = pi.playlist_id
            WHERE p.system_type = 'watch_later' AND pi.media_id IN ({ph})
            """,
            mids,
        ).fetchall()
    }
    liked_ids = {
        int(r[0])
        for r in conn.execute(
            f"""
            SELECT pi.media_id FROM playlist_items pi
            JOIN playlists p ON p.id = pi.playlist_id
            WHERE p.system_type = 'liked' AND pi.media_id IN ({ph})
            """,
            mids,
        ).fetchall()
    }

    cards: list[dict[str, Any]] = []
    for r in rows:
        mid = int(r["id"])
        alb = alb_map.get(mid)
        card = serialize_media_item(r, alb["title"] if alb else None)
        hr = hist_map.get(mid)
        card["album"] = alb
        card["position_ms"] = int(hr["position_ms"]) if hr else 0
        card["completed"] = bool(hr["completed"]) if hr else False
        card["watch_count"] = int(hr["watch_count"]) if hr else 0
        card["last_watched_at"] = int(hr["last_watched_at"]) if hr else None
        card["in_watch_later"] = mid in wl_ids
        card["is_liked"] = mid in liked_ids
        card["sprite_webp_url"] = f"/api/media/{mid}/sprite.webp"
        card["sprite_json_url"] = f"/api/media/{mid}/sprite.json"
        cards.append(card)
    return cards


@router.get("/feed")
def get_youtube_feed(
    filter: str = "all",
    sort: str = "newest",
    year: int | None = None,
    album_id: int | None = None,
    person_id: int | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(48, ge=1, le=200),
) -> dict[str, Any]:
    cfg, conn, _, _ = require_connected()
    base_where, params = _youtube_base_where(cfg)
    clauses = [base_where]
    joins = ""

    if filter == "continue_watching":
        joins += " JOIN watch_history wh ON wh.media_id = m.id"
        clauses.append("wh.completed = 0 AND wh.position_ms > 2000")
    elif filter == "unwatched":
        joins += " LEFT JOIN watch_history wh ON wh.media_id = m.id"
        clauses.append("wh.media_id IS NULL")
    elif filter == "long":
        clauses.append("COALESCE(m.duration_ms, 0) >= 300000")  # >= 5 minutes
    elif filter == "favorites":
        clauses.append("m.is_favorite = 1")

    if year is not None:
        clauses.append("m.taken_year = ?")
        params.append(year)
    if album_id is not None:
        joins += " JOIN album_media am ON am.media_id = m.id"
        clauses.append("am.album_id = ?")
        params.append(album_id)
    if person_id is not None:
        joins += " JOIN faces fc ON fc.media_id = m.id"
        clauses.append("fc.person_id = ?")
        params.append(person_id)

    order_sql = "m.taken_at DESC, m.id DESC"
    if filter == "continue_watching":
        order_sql = "wh.last_watched_at DESC"
    elif sort == "oldest":
        order_sql = "m.taken_at ASC, m.id ASC"
    elif sort == "longest":
        order_sql = "COALESCE(m.duration_ms, 0) DESC, m.taken_at DESC"
    elif sort == "random":
        order_sql = "RANDOM()"

    where_sql = " AND ".join(clauses)
    total = int(
        conn.execute(f"SELECT COUNT(DISTINCT m.id) FROM media m {joins} WHERE {where_sql}", params).fetchone()[0]
    )
    rows = conn.execute(
        f"SELECT DISTINCT m.* FROM media m {joins} WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()

    # Dynamic filter chips (top years + top video albums)
    top_years = [
        int(r[0])
        for r in conn.execute(
            f"""
            SELECT m.taken_year, COUNT(*) c FROM media m
            WHERE {base_where}
            GROUP BY m.taken_year ORDER BY m.taken_year DESC LIMIT 10
            """,
            params[: len(_youtube_base_where(cfg)[1])],
        ).fetchall()
    ]
    top_albums = [
        {"id": int(r["id"]), "title": r["title"], "count": int(r["c"])}
        for r in conn.execute(
            f"""
            SELECT a.id, a.title, COUNT(DISTINCT m.id) c
            FROM albums a
            JOIN album_media am ON am.album_id = a.id
            JOIN media m ON m.id = am.media_id
            WHERE {base_where}
            GROUP BY a.id ORDER BY c DESC LIMIT 8
            """,
            params[: len(_youtube_base_where(cfg)[1])],
        ).fetchall()
    ]

    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "videos": _enrich_video_cards(conn, rows),
        "chips": {"years": top_years, "albums": top_albums},
    }


@router.get("/videos/{media_id}")
def get_youtube_video_detail(media_id: int) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    row = conn.execute("SELECT * FROM media WHERE id = ? AND media_type = 'video'", (media_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Video not found")

    video = _enrich_video_cards(conn, [row])[0]
    albums = [
        dict(r)
        for r in conn.execute(
            "SELECT a.id, a.title, a.source FROM albums a JOIN album_media am ON am.album_id = a.id WHERE am.media_id = ?",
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
    people = [
        {"id": int(r["id"]), "name": r["name"] or f"Person #{r['id']}", "cover_url": f"/api/media/face/{r['cover_face_id']}" if r["cover_face_id"] else None}
        for r in conn.execute(
            """
            SELECT DISTINCT p.id, p.name, p.cover_face_id
            FROM people p JOIN faces f ON f.person_id = p.id
            WHERE f.media_id = ? AND p.is_hidden = 0
            """,
            (media_id,),
        ).fetchall()
    ]
    playlist_ids = [
        int(r[0])
        for r in conn.execute("SELECT playlist_id FROM playlist_items WHERE media_id = ?", (media_id,)).fetchall()
    ]

    video["albums"] = albums
    video["tags"] = tags
    video["people"] = people
    video["playlist_ids"] = playlist_ids
    video["file_size"] = int(row["file_size"])
    video["bitrate"] = row["bitrate"]
    return {"video": video}


@router.get("/videos/{media_id}/up-next")
def get_up_next(
    media_id: int,
    playlist_id: int | None = None,
    album_id: int | None = None,
    limit: int = Query(15, ge=1, le=50),
) -> dict[str, Any]:
    """Smart YouTube Up Next ranking: playlist -> album -> same trip (±3 days) -> shared people -> CLIP similarity -> recent."""
    cfg, conn, _, data_dir = require_connected()
    cur = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    if not cur:
        raise HTTPException(status_code=404, detail="Video not found")

    base_where, base_params = _youtube_base_where(cfg)
    chosen_ids: list[int] = []
    seen: set[int] = {media_id}

    def _add_rows(rows: list[sqlite3.Row]) -> None:
        for r in rows:
            mid = int(r["id"])
            if mid not in seen:
                seen.add(mid)
                chosen_ids.append(mid)
                if len(chosen_ids) >= limit:
                    return

    # 1. Explicit playlist continuation
    if playlist_id is not None and len(chosen_ids) < limit:
        rows = conn.execute(
            f"""
            SELECT m.id FROM media m
            JOIN playlist_items pi ON pi.media_id = m.id
            WHERE pi.playlist_id = ? AND {base_where}
            ORDER BY pi.position ASC
            """,
            [playlist_id, *base_params],
        ).fetchall()
        _add_rows(rows)

    # 2. Same album (either passed or inferred)
    if len(chosen_ids) < limit:
        alb_ids = [album_id] if album_id is not None else [
            int(r[0])
            for r in conn.execute("SELECT album_id FROM album_media WHERE media_id = ?", (media_id,)).fetchall()
        ]
        if alb_ids:
            ph = ",".join("?" * len(alb_ids))
            rows = conn.execute(
                f"""
                SELECT DISTINCT m.id FROM media m
                JOIN album_media am ON am.media_id = m.id
                WHERE am.album_id IN ({ph}) AND {base_where}
                ORDER BY m.taken_at ASC
                LIMIT ?
                """,
                [*alb_ids, *base_params, limit],
            ).fetchall()
            _add_rows(rows)

    # 3. Same trip / ±3 days window
    if len(chosen_ids) < limit:
        t = int(cur["taken_at"])
        window = 3 * 86400
        rows = conn.execute(
            f"""
            SELECT m.id FROM media m
            WHERE {base_where} AND m.taken_at BETWEEN ? AND ?
            ORDER BY ABS(m.taken_at - ?) ASC
            LIMIT ?
            """,
            [*base_params, t - window, t + window, t, limit],
        ).fetchall()
        _add_rows(rows)

    # 4. Shared people
    if len(chosen_ids) < limit:
        rows = conn.execute(
            f"""
            SELECT DISTINCT m.id FROM media m
            JOIN faces f1 ON f1.media_id = m.id
            JOIN faces f2 ON f2.person_id = f1.person_id
            WHERE f2.media_id = ? AND f1.person_id IS NOT NULL AND {base_where}
            ORDER BY m.taken_at DESC
            LIMIT ?
            """,
            [media_id, *base_params, limit],
        ).fetchall()
        _add_rows(rows)

    # 5. CLIP visual similarity
    if len(chosen_ids) < limit:
        sim_hits = get_clip_store().similar_to_media(data_dir, media_id, top_k=25)
        if sim_hits:
            sim_ids = [mid for mid, _ in sim_hits if mid not in seen]
            if sim_ids:
                ph = ",".join("?" * len(sim_ids))
                valid_set = {
                    int(r[0])
                    for r in conn.execute(
                        f"SELECT m.id FROM media m WHERE m.id IN ({ph}) AND {base_where}",
                        [*sim_ids, *base_params],
                    ).fetchall()
                }
                for mid in sim_ids:
                    if mid in valid_set and mid not in seen:
                        seen.add(mid)
                        chosen_ids.append(mid)
                        if len(chosen_ids) >= limit:
                            break

    # 6. Recent unwatched / general fallback
    if len(chosen_ids) < limit:
        rows = conn.execute(
            f"""
            SELECT m.id FROM media m
            LEFT JOIN watch_history wh ON wh.media_id = m.id
            WHERE {base_where}
            ORDER BY (wh.media_id IS NULL) DESC, m.taken_at DESC
            LIMIT ?
            """,
            [*base_params, limit * 2],
        ).fetchall()
        _add_rows(rows)

    if not chosen_ids:
        return {"videos": []}

    ph = ",".join("?" * len(chosen_ids))
    row_by_id = {
        int(r["id"]): r
        for r in conn.execute(f"SELECT * FROM media WHERE id IN ({ph})", chosen_ids).fetchall()
    }
    ordered_rows = [row_by_id[mid] for mid in chosen_ids if mid in row_by_id]
    return {"videos": _enrich_video_cards(conn, ordered_rows)}


@router.post("/videos/{media_id}/progress")
def save_watch_progress(media_id: int, payload: WatchProgressPayload) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    if not conn.execute("SELECT id FROM media WHERE id = ?", (media_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Video not found")
    now = int(time.time())
    pos = max(0, int(payload.position_ms))
    comp = 1 if payload.completed else 0
    with get_db_manager().write_tx() as wconn:
        existing = wconn.execute("SELECT watch_count FROM watch_history WHERE media_id = ?", (media_id,)).fetchone()
        if existing:
            wconn.execute(
                """
                UPDATE watch_history
                SET position_ms = ?, completed = ?, last_watched_at = ?
                WHERE media_id = ?
                """,
                (pos, comp, now, media_id),
            )
        else:
            wconn.execute(
                """
                INSERT INTO watch_history (media_id, position_ms, completed, watch_count, last_watched_at)
                VALUES (?, ?, ?, 1, ?)
                """,
                (media_id, pos, comp, now),
            )
    return {"ok": True, "position_ms": pos, "completed": bool(comp)}


@router.get("/history")
def get_watch_history(limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    cfg, conn, _, _ = require_connected()
    base_where, params = _youtube_base_where(cfg)
    rows = conn.execute(
        f"""
        SELECT m.*
        FROM watch_history wh
        JOIN media m ON m.id = wh.media_id
        WHERE {base_where}
        ORDER BY wh.last_watched_at DESC
        LIMIT ?
        """,
        [*params, limit],
    ).fetchall()
    return {"videos": _enrich_video_cards(conn, rows)}


@router.delete("/history/{media_id}")
def delete_history_item(media_id: int) -> dict[str, Any]:
    _, _, _, _ = require_connected()
    with get_db_manager().write_tx() as wconn:
        wconn.execute("DELETE FROM watch_history WHERE media_id = ?", (media_id,))
    return {"ok": True}


@router.delete("/history")
def clear_watch_history() -> dict[str, Any]:
    _, _, _, _ = require_connected()
    with get_db_manager().write_tx() as wconn:
        wconn.execute("DELETE FROM watch_history")
    return {"ok": True}


@router.get("/playlists")
def list_playlists() -> dict[str, Any]:
    cfg, conn, _, _ = require_connected()
    base_where, params = _youtube_base_where(cfg)
    rows = conn.execute(
        """
        SELECT p.*,
               COUNT(pi.media_id) AS item_count,
               (SELECT pi2.media_id FROM playlist_items pi2 WHERE pi2.playlist_id = p.id ORDER BY pi2.position ASC LIMIT 1) AS cover_id
        FROM playlists p
        LEFT JOIN playlist_items pi ON pi.playlist_id = p.id
        GROUP BY p.id
        ORDER BY (p.system_type IS NOT NULL) DESC, p.created_at DESC
        """
    ).fetchall()

    # Also expose Takeout Albums that contain at least 1 YouTube video as album-playlists
    alb_rows = conn.execute(
        f"""
        SELECT a.id, a.title, a.description, COUNT(DISTINCT m.id) AS item_count, MIN(m.id) AS cover_id
        FROM albums a
        JOIN album_media am ON am.album_id = a.id
        JOIN media m ON m.id = am.media_id
        WHERE {base_where}
        GROUP BY a.id
        HAVING item_count > 0
        ORDER BY item_count DESC, a.title ASC
        """,
        params,
    ).fetchall()

    return {
        "playlists": [
            {
                "id": int(r["id"]),
                "title": r["title"],
                "description": r["description"] or "",
                "system_type": r["system_type"],
                "item_count": int(r["item_count"] or 0),
                "cover_url": f"/api/media/{r['cover_id']}/thumb" if r["cover_id"] else None,
            }
            for r in rows
        ],
        "album_playlists": [
            {
                "album_id": int(r["id"]),
                "title": r["title"],
                "description": r["description"] or "",
                "item_count": int(r["item_count"]),
                "cover_url": f"/api/media/{r['cover_id']}/thumb" if r["cover_id"] else None,
            }
            for r in alb_rows
        ],
    }


@router.post("/playlists")
def create_playlist(payload: PlaylistCreate) -> dict[str, Any]:
    _, _, _, _ = require_connected()
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Playlist title is required")
    now = int(time.time())
    with get_db_manager().write_tx() as wconn:
        cur = wconn.execute(
            "INSERT INTO playlists (title, description, system_type, created_at) VALUES (?, ?, NULL, ?)",
            (title, payload.description.strip(), now),
        )
        pid = int(cur.lastrowid)
        for idx, mid in enumerate(payload.media_ids):
            wconn.execute(
                "INSERT OR IGNORE INTO playlist_items (playlist_id, media_id, position, added_at) VALUES (?, ?, ?, ?)",
                (pid, mid, idx, now),
            )
    return get_playlist_detail(pid)


@router.get("/playlists/{playlist_id}")
def get_playlist_detail(playlist_id: int) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    pl = conn.execute("SELECT * FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
    if not pl:
        raise HTTPException(status_code=404, detail="Playlist not found")
    rows = conn.execute(
        """
        SELECT m.*
        FROM media m
        JOIN playlist_items pi ON pi.media_id = m.id
        WHERE pi.playlist_id = ? AND m.in_trash = 0 AND m.is_hidden = 0
        ORDER BY pi.position ASC, pi.added_at DESC
        """,
        (playlist_id,),
    ).fetchall()
    return {
        "playlist": {
            "id": int(pl["id"]),
            "title": pl["title"],
            "description": pl["description"] or "",
            "system_type": pl["system_type"],
            "item_count": len(rows),
        },
        "videos": _enrich_video_cards(conn, rows),
    }


@router.patch("/playlists/{playlist_id}")
def patch_playlist(playlist_id: int, payload: PlaylistPatch) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    pl = conn.execute("SELECT * FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
    if not pl:
        raise HTTPException(status_code=404, detail="Playlist not found")
    with get_db_manager().write_tx() as wconn:
        if payload.title is not None and payload.title.strip() and pl["system_type"] is None:
            wconn.execute("UPDATE playlists SET title = ? WHERE id = ?", (payload.title.strip(), playlist_id))
        if payload.description is not None:
            wconn.execute("UPDATE playlists SET description = ? WHERE id = ?", (payload.description, playlist_id))
    return get_playlist_detail(playlist_id)


@router.delete("/playlists/{playlist_id}")
def delete_playlist(playlist_id: int) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    pl = conn.execute("SELECT system_type FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
    if not pl:
        raise HTTPException(status_code=404, detail="Playlist not found")
    if pl["system_type"] is not None:
        raise HTTPException(status_code=400, detail="Cannot delete system playlist")
    with get_db_manager().write_tx() as wconn:
        wconn.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))
    return {"ok": True}


@router.post("/playlists/{playlist_id}/items")
def add_to_playlist(playlist_id: int, payload: PlaylistAddItem) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    if not conn.execute("SELECT id FROM playlists WHERE id = ?", (playlist_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Playlist not found")
    now = int(time.time())
    with get_db_manager().write_tx() as wconn:
        max_pos = wconn.execute(
            "SELECT COALESCE(MAX(position), -1) FROM playlist_items WHERE playlist_id = ?",
            (playlist_id,),
        ).fetchone()[0]
        wconn.execute(
            "INSERT OR IGNORE INTO playlist_items (playlist_id, media_id, position, added_at) VALUES (?, ?, ?, ?)",
            (playlist_id, payload.media_id, int(max_pos) + 1, now),
        )
    return {"ok": True}


@router.delete("/playlists/{playlist_id}/items/{media_id}")
def remove_from_playlist(playlist_id: int, media_id: int) -> dict[str, Any]:
    _, _, _, _ = require_connected()
    with get_db_manager().write_tx() as wconn:
        wconn.execute(
            "DELETE FROM playlist_items WHERE playlist_id = ? AND media_id = ?",
            (playlist_id, media_id),
        )
    return {"ok": True}
