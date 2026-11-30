"""Integration tests for FastAPI endpoints, thumbnails, sprites, HTTP 206 streaming, HEVC transcoding, and edits."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.deps import set_manually_disconnected
from backend.config import MeTubeConfig, save_config
from backend.db.database import get_db_manager
from backend.indexer.pipeline import IndexPipeline
from backend.main import app
from scripts.generate_mock_takeout import generate_mock_takeout


def test_end_to_end_photos_youtube_and_streaming(tmp_path: Path, monkeypatch) -> None:
    out = generate_mock_takeout(tmp_path / "fixture", include_zip=False)
    takeout_gp = out["extracted_takeout"]
    data_dir = tmp_path / ".metube-data"
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("METUBE_CONFIG_PATH", str(cfg_path))
    set_manually_disconnected(False)

    cfg = MeTubeConfig(takeout_path=str(takeout_gp), data_dir=str(data_dir), drive_mount=str(tmp_path))
    save_config(cfg)

    db = get_db_manager()
    db.configure(data_dir, disconnected=False)
    pipe = IndexPipeline(db=db)
    pipe._run_stage1_scan(takeout_gp, data_dir)
    pipe._run_stage2_thumbs(takeout_gp, data_dir)

    with TestClient(app) as client:
        # 1. System status & strict offline CSP header
        r = client.get("/api/system/status")
        assert r.status_code == 200
        assert "default-src 'self'" in r.headers.get("content-security-policy", "")
        st = r.json()
        assert st["drive"]["connected"] is True
        assert st["counts"]["youtube_videos"] == 3  # 8s H.264 + 6s HEVC + 7s vertical (excludes 2s clip & Motion Photo!)

        # 2. Photos timeline & buckets
        r = client.get("/api/photos/timeline/buckets")
        assert r.status_code == 200
        assert r.json()["total"] == 12  # excludes Archive, Trash, Locked, and Motion companion

        r = client.get("/api/photos/items?limit=50")
        assert r.status_code == 200
        items = r.json()["items"]
        assert len(items) == 12

        # HEIC & DNG thumbnails + previews serve valid bytes
        heic_item = next(i for i in items if i["orig_filename"].endswith(".heic"))
        assert client.get(heic_item["thumb_url"]).status_code == 200
        assert client.get(heic_item["preview_url"]).headers["content-type"] == "image/webp"

        dng_item = next(i for i in items if i["orig_filename"].endswith(".DNG"))
        assert client.get(dng_item["preview_url"]).headers["content-type"] == "image/jpeg"

        # 3. Local YouTube feed: zero Shorts, excludes <4s & Motion Photo
        r = client.get("/api/youtube/feed")
        assert r.status_code == 200
        vids = r.json()["videos"]
        assert len(vids) == 3
        v_names = {v["orig_filename"] for v in vids}
        assert "VID_20230815_160000.mp4" in v_names
        assert "VID_20230901_100000.mov" in v_names
        assert "VID_20240210_090000.mp4" in v_names
        assert "CLIP_20240211_100000.mp4" not in v_names
        assert "PXL_20230101_120000.MP" not in v_names

        # 4. HTTP 206 byte-range streaming on H.264 + Sprite sheet
        h264 = next(v for v in vids if v["orig_filename"] == "VID_20230815_160000.mp4")
        rs = client.get(h264["stream_url"], headers={"Range": "bytes=0-1023"})
        assert rs.status_code == 206
        assert rs.headers["accept-ranges"] == "bytes"
        assert len(rs.content) == 1024

        assert client.get(h264["sprite_webp_url"]).status_code == 200
        s_meta = client.get(h264["sprite_json_url"]).json()
        assert s_meta["count"] >= 4

        # 5. HEVC MOV on-demand transcoding + cache
        hevc = next(v for v in vids if v["orig_filename"] == "VID_20230901_100000.mov")
        assert hevc["browser_playable"] is False
        rt = client.get(hevc["stream_url"], headers={"Range": "bytes=0-2047"})
        assert rt.status_code == 206
        assert rt.headers["content-type"] == "video/mp4"
        assert len(rt.content) == 2048

        # 6. Non-destructive metadata edit & FTS5 search
        re = client.patch(
            f"/api/media/{h264['id']}",
            json={"custom_title": "Epic Alpine Trek", "tags": ["trekking", "alpine"]},
        )
        assert re.status_code == 200
        assert re.json()["item"]["title"] == "Epic Alpine Trek"

        r_search = client.get("/api/search?q=Alpine&scope=youtube")
        assert r_search.status_code == 200
        assert r_search.json()["items"][0]["id"] == h264["id"]

        # 7. Watch progress, Playlists, Up Next
        assert client.post(f"/api/youtube/videos/{h264['id']}/progress", json={"position_ms": 4200, "completed": False}).status_code == 200
        hist = client.get("/api/youtube/history").json()["videos"]
        assert hist[0]["id"] == h264["id"]
        assert hist[0]["position_ms"] == 4200

        pl = client.post("/api/youtube/playlists", json={"title": "Trek Favorites", "media_ids": [h264["id"]]}).json()
        assert pl["playlist"]["item_count"] == 1

        up_next = client.get(f"/api/youtube/videos/{h264['id']}/up-next").json()["videos"]
        assert len(up_next) == 2

        # 8. Safe disconnect & reconnect
        assert client.post("/api/system/drive/safe-disconnect").status_code == 200
        assert client.get("/api/photos/items").status_code == 503
        assert client.post("/api/system/drive/reconnect").status_code == 200
        assert client.get("/api/photos/items").status_code == 200
