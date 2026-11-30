"""People & Face clustering management API."""
from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.api.deps import require_connected
from backend.db.database import get_db_manager, rebuild_fts_for_media
from backend.indexer.ai_faces import get_face_store, recluster_faces

router = APIRouter(prefix="/api/people", tags=["people"])


class PersonPatch(BaseModel):
    name: str | None = None
    is_hidden: bool | None = None
    cover_face_id: int | None = None


class MergePeopleRequest(BaseModel):
    source_ids: list[int]
    target_id: int


class RemoveFacesRequest(BaseModel):
    face_ids: list[int]
    split_into_new_person: bool = True


@router.get("")
def list_people(include_hidden: bool = False) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    where = "" if include_hidden else "WHERE p.is_hidden = 0"
    rows = conn.execute(
        f"""
        SELECT p.id, p.name, p.cover_face_id, p.is_hidden, p.created_at,
               COUNT(DISTINCT f.media_id) AS media_count,
               COUNT(f.id) AS face_count,
               COALESCE(p.cover_face_id, MIN(f.id)) AS effective_face_id
        FROM people p
        LEFT JOIN faces f ON f.person_id = p.id
        {where}
        GROUP BY p.id
        HAVING face_count > 0
        ORDER BY (p.name IS NOT NULL AND p.name != '') DESC, media_count DESC, p.id ASC
        """
    ).fetchall()
    return {
        "people": [
            {
                "id": int(r["id"]),
                "name": r["name"],
                "display_name": r["name"] or f"Person #{r['id']}",
                "is_hidden": bool(r["is_hidden"]),
                "media_count": int(r["media_count"]),
                "face_count": int(r["face_count"]),
                "cover_face_id": r["effective_face_id"],
                "cover_url": f"/api/media/face/{r['effective_face_id']}" if r["effective_face_id"] else None,
            }
            for r in rows
        ]
    }


@router.get("/{person_id}")
def get_person_detail(person_id: int) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    p = conn.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
    if not p:
        raise HTTPException(status_code=404, detail="Person not found")
    faces = conn.execute(
        """
        SELECT f.id AS face_id, f.media_id, f.frame_ms, f.det_score, m.media_type, m.taken_at
        FROM faces f
        JOIN media m ON m.id = f.media_id
        WHERE f.person_id = ?
        ORDER BY m.taken_at DESC
        LIMIT 200
        """,
        (person_id,),
    ).fetchall()
    cover = p["cover_face_id"] or (faces[0]["face_id"] if faces else None)
    return {
        "person": {
            "id": int(p["id"]),
            "name": p["name"],
            "display_name": p["name"] or f"Person #{p['id']}",
            "is_hidden": bool(p["is_hidden"]),
            "cover_face_id": cover,
            "cover_url": f"/api/media/face/{cover}" if cover else None,
        },
        "faces": [
            {
                "face_id": int(f["face_id"]),
                "media_id": int(f["media_id"]),
                "frame_ms": int(f["frame_ms"]),
                "media_type": f["media_type"],
                "crop_url": f"/api/media/face/{f['face_id']}",
            }
            for f in faces
        ],
    }


@router.patch("/{person_id}")
def update_person(person_id: int, payload: PersonPatch) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    if not conn.execute("SELECT id FROM people WHERE id = ?", (person_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Person not found")
    fields = payload.model_fields_set
    with get_db_manager().write_tx() as wconn:
        if "name" in fields:
            nm = payload.name.strip() if payload.name else None
            wconn.execute("UPDATE people SET name = ? WHERE id = ?", (nm or None, person_id))
            wconn.execute("UPDATE faces SET is_manual_override = 1 WHERE person_id = ?", (person_id,))
        if "is_hidden" in fields and payload.is_hidden is not None:
            wconn.execute("UPDATE people SET is_hidden = ? WHERE id = ?", (1 if payload.is_hidden else 0, person_id))
        if "cover_face_id" in fields and payload.cover_face_id is not None:
            wconn.execute("UPDATE people SET cover_face_id = ? WHERE id = ?", (payload.cover_face_id, person_id))

        mids = [
            int(r[0])
            for r in wconn.execute("SELECT DISTINCT media_id FROM faces WHERE person_id = ?", (person_id,)).fetchall()
        ]
        for mid in mids:
            rebuild_fts_for_media(wconn, mid)

    return get_person_detail(person_id)


@router.post("/merge")
def merge_people(payload: MergePeopleRequest) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    if not conn.execute("SELECT id FROM people WHERE id = ?", (payload.target_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Target person not found")
    src_ids = [pid for pid in payload.source_ids if pid != payload.target_id]
    if not src_ids:
        return get_person_detail(payload.target_id)

    with get_db_manager().write_tx() as wconn:
        ph = ",".join("?" * len(src_ids))
        touched = [
            int(r[0])
            for r in wconn.execute(f"SELECT DISTINCT media_id FROM faces WHERE person_id IN ({ph})", src_ids).fetchall()
        ]
        wconn.execute(
            f"UPDATE faces SET person_id = ?, is_manual_override = 1 WHERE person_id IN ({ph})",
            [payload.target_id, *src_ids],
        )
        wconn.execute("UPDATE faces SET is_manual_override = 1 WHERE person_id = ?", (payload.target_id,))
        wconn.execute(f"DELETE FROM people WHERE id IN ({ph})", src_ids)
        for mid in touched:
            rebuild_fts_for_media(wconn, mid)

    return get_person_detail(payload.target_id)


@router.post("/{person_id}/remove-faces")
def remove_faces_from_person(person_id: int, payload: RemoveFacesRequest) -> dict[str, Any]:
    _, conn, _, _ = require_connected()
    if not payload.face_ids:
        return {"ok": True}
    now = int(time.time())
    with get_db_manager().write_tx() as wconn:
        ph = ",".join("?" * len(payload.face_ids))
        touched = [
            int(r[0])
            for r in wconn.execute(f"SELECT DISTINCT media_id FROM faces WHERE id IN ({ph})", payload.face_ids).fetchall()
        ]
        if payload.split_into_new_person:
            cur = wconn.execute(
                "INSERT INTO people (name, cover_face_id, is_hidden, created_at) VALUES (NULL, ?, 0, ?)",
                (payload.face_ids[0], now),
            )
            new_pid = int(cur.lastrowid)
            wconn.execute(
                f"UPDATE faces SET person_id = ?, is_manual_override = 1 WHERE id IN ({ph}) AND person_id = ?",
                [new_pid, *payload.face_ids, person_id],
            )
        else:
            wconn.execute(
                f"UPDATE faces SET person_id = NULL, is_manual_override = 1 WHERE id IN ({ph}) AND person_id = ?",
                [*payload.face_ids, person_id],
            )
        for mid in touched:
            rebuild_fts_for_media(wconn, mid)
    return {"ok": True}


@router.post("/recluster")
def trigger_recluster() -> dict[str, Any]:
    _, _, _, data_dir = require_connected()
    vectors = get_face_store().get_vectors(data_dir)
    with get_db_manager().write_tx() as wconn:
        stats = recluster_faces(wconn, vectors)
    return {"ok": True, "stats": stats}
