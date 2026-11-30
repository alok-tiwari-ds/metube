"""System, USB drive lifecycle, configuration, and indexer control API."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.api.deps import is_manually_disconnected, set_manually_disconnected, sync_db_with_config
from backend.config import (
    MeTubeConfig,
    check_drive_status,
    discover_usb_candidates,
    infer_mount_point,
    load_config,
    save_config,
)
from backend.db.database import get_db_manager
from backend.indexer.ai_clip import get_clip_store
from backend.indexer.ai_faces import get_face_store
from backend.indexer.pipeline import get_pipeline
from backend.indexer.takeout_inspect import inspect_path

router = APIRouter(prefix="/api/system", tags=["system"])


class ConfigUpdate(BaseModel):
    takeout_path: str | None = None
    data_dir: str | None = None
    min_youtube_duration_sec: float | None = None
    hide_motion_photos_in_youtube: bool | None = None
    transcode_cache_max_gb: float | None = None
    ai_threads: int | None = None
    face_model: str | None = None


class IndexStartRequest(BaseModel):
    stage: str = "all"
    limit: int | None = None


class InspectRequest(BaseModel):
    path: str


@router.get("/status")
def get_system_status() -> dict[str, Any]:
    cfg, drive_status = sync_db_with_config()
    pipeline_status = get_pipeline().get_status()
    counts: dict[str, int] = {
        "total_media": 0,
        "photos": 0,
        "videos": 0,
        "youtube_videos": 0,
        "albums": 0,
        "people": 0,
        "thumbs_ready": 0,
        "sprites_ready": 0,
        "clip_indexed": 0,
        "faces_indexed": 0,
    }
    if drive_status["connected"]:
        try:
            conn = get_db_manager().get_conn()
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_media,
                    SUM(CASE WHEN media_type='photo' AND in_trash=0 AND is_locked=0 AND is_hidden=0 THEN 1 ELSE 0 END) AS photos,
                    SUM(CASE WHEN media_type='video' AND is_motion_companion=0 AND in_trash=0 AND is_locked=0 AND is_hidden=0 THEN 1 ELSE 0 END) AS videos,
                    SUM(CASE WHEN media_type='video' AND in_trash=0 AND is_locked=0 AND is_hidden=0
                        AND (? = 0 OR is_motion_companion=0)
                        AND COALESCE(duration_ms, 0) >= ? THEN 1 ELSE 0 END) AS youtube_videos,
                    SUM(CASE WHEN thumb_ready=1 THEN 1 ELSE 0 END) AS thumbs_ready,
                    SUM(CASE WHEN sprite_ready=1 THEN 1 ELSE 0 END) AS sprites_ready,
                    SUM(CASE WHEN clip_indexed=1 THEN 1 ELSE 0 END) AS clip_indexed,
                    SUM(CASE WHEN faces_indexed=1 THEN 1 ELSE 0 END) AS faces_indexed
                FROM media
                """,
                (1 if cfg.hide_motion_photos_in_youtube else 0, int(cfg.min_youtube_duration_sec * 1000)),
            ).fetchone()
            if row:
                for k in ("total_media", "photos", "videos", "youtube_videos", "thumbs_ready", "sprites_ready", "clip_indexed", "faces_indexed"):
                    counts[k] = int(row[k] or 0)
            counts["albums"] = int(conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0])
            counts["people"] = int(conn.execute("SELECT COUNT(*) FROM people WHERE is_hidden = 0").fetchone()[0])
        except Exception:
            pass

    return {
        "drive": drive_status,
        "config": cfg.to_dict(),
        "indexer": pipeline_status,
        "counts": counts,
    }


@router.get("/drive/discover")
def discover_drives() -> dict[str, Any]:
    return {"candidates": discover_usb_candidates()}


@router.post("/config")
def update_config(payload: ConfigUpdate) -> dict[str, Any]:
    cfg = load_config()
    if payload.takeout_path is not None:
        cfg.takeout_path = payload.takeout_path
        cfg.drive_mount = str(infer_mount_point(Path(payload.takeout_path)))
    if payload.data_dir is not None:
        cfg.data_dir = payload.data_dir
    if payload.min_youtube_duration_sec is not None:
        cfg.min_youtube_duration_sec = max(0.0, float(payload.min_youtube_duration_sec))
    if payload.hide_motion_photos_in_youtube is not None:
        cfg.hide_motion_photos_in_youtube = payload.hide_motion_photos_in_youtube
    if payload.transcode_cache_max_gb is not None:
        cfg.transcode_cache_max_gb = max(0.5, float(payload.transcode_cache_max_gb))
    if payload.ai_threads is not None:
        cfg.ai_threads = max(1, min(16, int(payload.ai_threads)))
    if payload.face_model is not None:
        cfg.face_model = payload.face_model

    save_config(cfg)
    set_manually_disconnected(False)
    _, status = sync_db_with_config()
    return {"config": cfg.to_dict(), "drive": status}


@router.post("/drive/safe-disconnect")
def safe_disconnect_drive() -> dict[str, Any]:
    get_pipeline().stop(timeout=10.0)
    get_clip_store().save()
    get_face_store().save()
    get_db_manager().safe_disconnect()
    set_manually_disconnected(True)
    return {"ok": True, "message": "Database checkpointed and closed. Safe to unmount USB drive."}


@router.post("/drive/reconnect")
def reconnect_drive() -> dict[str, Any]:
    set_manually_disconnected(False)
    cfg = load_config()
    status = check_drive_status(cfg, disconnected_manually=False)
    if not status["connected"]:
        raise HTTPException(status_code=503, detail={"error": "drive_not_found", "drive": status})
    if cfg.data_dir:
        get_db_manager().reconnect(cfg.data_dir)
    return {"ok": True, "drive": status}


@router.post("/inspect")
def inspect_takeout_endpoint(payload: InspectRequest) -> dict[str, Any]:
    return inspect_path(payload.path)


@router.post("/index/start")
def start_index(payload: IndexStartRequest) -> dict[str, Any]:
    cfg, status = sync_db_with_config()
    if not status["connected"]:
        raise HTTPException(status_code=503, detail="USB drive is disconnected")
    started = get_pipeline().start(stage=payload.stage, limit=payload.limit, cfg=cfg)
    return {"started": started, "indexer": get_pipeline().get_status()}


@router.post("/index/pause")
def pause_index() -> dict[str, Any]:
    get_pipeline().pause()
    return {"indexer": get_pipeline().get_status()}


@router.post("/index/resume")
def resume_index() -> dict[str, Any]:
    get_pipeline().resume()
    return {"indexer": get_pipeline().get_status()}


@router.post("/index/stop")
def stop_index() -> dict[str, Any]:
    get_pipeline().stop(timeout=10.0)
    return {"indexer": get_pipeline().get_status()}


@router.get("/index/progress")
def index_progress() -> dict[str, Any]:
    return {"indexer": get_pipeline().get_status()}
