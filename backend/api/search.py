"""Hybrid Search API: SQLite FTS5 + ONNX CLIP cosine similarity merged with Reciprocal Rank Fusion."""
from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Query

from backend.api.deps import require_connected, serialize_media_item
from backend.api.youtube import _enrich_video_cards
from backend.indexer.ai_clip import get_clip_embedder, get_clip_store

router = APIRouter(prefix="/api/search", tags=["search"])


def _safe_fts_query(q: str) -> str:
    tokens = re.findall(r"[\w]+", q, flags=re.UNICODE)
    if not tokens:
        return ""
    return " ".join(f'"{t}"*' for t in tokens)


@router.get("")
def hybrid_search(
    q: str = "",
    mode: str = "hybrid",        # hybrid | keyword | semantic
    scope: str = "all",          # all | photos | youtube
    media_type: str | None = None,
    year: int | None = None,
    person_id: int | None = None,
    album_id: int | None = None,
    location: str | None = None,
    limit: int = Query(80, ge=1, le=200),
) -> dict[str, Any]:
    cfg, conn, _, data_dir = require_connected()
    query_str = q.strip()

    clauses = [
        "m.in_trash = 0",
        "m.is_locked = 0",
        "m.is_hidden = 0",
        "m.is_motion_companion = 0",
    ]
    params: list[Any] = []
    joins = ""

    if scope == "youtube":
        clauses.append("m.media_type = 'video'")
        min_ms = int(cfg.min_youtube_duration_sec * 1000)
        if min_ms > 0:
            clauses.append("COALESCE(m.duration_ms, 0) >= ?")
            params.append(min_ms)
    elif media_type in ("photo", "video"):
        clauses.append("m.media_type = ?")
        params.append(media_type)

    if year is not None:
        clauses.append("m.taken_year = ?")
        params.append(year)
    if location:
        clauses.append("(m.location_city LIKE ? OR m.location_country LIKE ?)")
        like_loc = f"%{location}%"
        params.extend([like_loc, like_loc])
    if album_id is not None:
        joins += " JOIN album_media am ON am.media_id = m.id"
        clauses.append("am.album_id = ?")
        params.append(album_id)
    if person_id is not None:
        joins += " JOIN faces fc ON fc.media_id = m.id"
        clauses.append("fc.person_id = ?")
        params.append(person_id)

    base_where = " AND ".join(clauses)

    # Filter-only search when q is empty
    if not query_str:
        rows = conn.execute(
            f"""
            SELECT DISTINCT m.* FROM media m {joins}
            WHERE {base_where}
            ORDER BY m.taken_at DESC LIMIT ?
            """,
            [*params, limit],
        ).fetchall()
        items = _enrich_video_cards(conn, rows) if scope == "youtube" else [serialize_media_item(r) for r in rows]
        return {"query": query_str, "mode": mode, "semantic_active": False, "items": items}

    # 1. Keyword FTS5 hits
    fts_ranks: dict[int, int] = {}
    if mode in ("hybrid", "keyword"):
        fts_expr = _safe_fts_query(query_str)
        if fts_expr:
            try:
                fts_rows = conn.execute(
                    f"""
                    SELECT DISTINCT m.id, bm25(media_fts) AS rank_score
                    FROM media_fts
                    JOIN media m ON m.id = media_fts.media_id
                    {joins}
                    WHERE media_fts MATCH ? AND {base_where}
                    ORDER BY rank_score ASC
                    LIMIT ?
                    """,
                    [fts_expr, *params, limit * 2],
                ).fetchall()
                for rank, r in enumerate(fts_rows):
                    fts_ranks[int(r["id"])] = rank + 1
            except Exception:
                pass

    # 2. CLIP Semantic vector hits
    clip_ranks: dict[int, tuple[int, float, int]] = {}  # media_id -> (rank, score, best_frame_ms)
    semantic_active = False
    clip_emb = get_clip_embedder()
    if mode in ("hybrid", "semantic") and clip_emb.is_available(data_dir):
        clip_store = get_clip_store()
        q_vec = clip_emb.encode_text(data_dir, query_str)
        hits = clip_store.search_by_vector(data_dir, q_vec, top_k=limit * 2)
        if hits:
            semantic_active = True
            hit_ids = [h[0] for h in hits]
            ph = ",".join("?" * len(hit_ids))
            valid_ids = {
                int(r[0])
                for r in conn.execute(
                    f"SELECT DISTINCT m.id FROM media m {joins} WHERE m.id IN ({ph}) AND {base_where}",
                    [*hit_ids, *params],
                ).fetchall()
            }
            rank_counter = 0
            for mid, sc, fms in hits:
                if mid in valid_ids:
                    rank_counter += 1
                    clip_ranks[mid] = (rank_counter, sc, fms)

    # 3. Reciprocal Rank Fusion (RRF)
    all_ids = set(fts_ranks.keys()) | set(clip_ranks.keys())
    if not all_ids:
        return {"query": query_str, "mode": mode, "semantic_active": semantic_active, "items": []}

    rrf_k = 60.0
    scored: list[tuple[float, int]] = []
    for mid in all_ids:
        score = 0.0
        if mid in fts_ranks:
            score += 1.2 / (rrf_k + fts_ranks[mid])
        if mid in clip_ranks:
            score += 1.0 / (rrf_k + clip_ranks[mid][0])
        scored.append((score, mid))

    scored.sort(key=lambda x: x[0], reverse=True)
    ordered_ids = [mid for _, mid in scored[:limit]]

    ph = ",".join("?" * len(ordered_ids))
    row_map = {
        int(r["id"]): r
        for r in conn.execute(f"SELECT * FROM media WHERE id IN ({ph})", ordered_ids).fetchall()
    }
    ordered_rows = [row_map[mid] for mid in ordered_ids if mid in row_map]

    if scope == "youtube":
        items = _enrich_video_cards(conn, ordered_rows)
    else:
        items = [serialize_media_item(r) for r in ordered_rows]

    for item in items:
        mid = int(item["id"])
        if mid in clip_ranks:
            item["match_score"] = round(clip_ranks[mid][1], 4)
            item["best_frame_ms"] = clip_ranks[mid][2]
        else:
            item["match_score"] = None
            item["best_frame_ms"] = 0

    return {
        "query": query_str,
        "mode": mode,
        "semantic_active": semantic_active,
        "items": items,
    }
