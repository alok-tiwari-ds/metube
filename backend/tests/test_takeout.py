"""Tests for Google Photos Takeout parsing, deduplication, motion pairing, and read-only enforcement."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from backend.config import MeTubeConfig, save_config
from backend.db.database import get_db_manager
from backend.indexer.pipeline import IndexPipeline
from backend.indexer.takeout_inspect import extract_archives, inspect_path
from scripts.generate_mock_takeout import generate_mock_takeout


def _snapshot_tree_hashes(root: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for dp, _, fns in os.walk(root):
        for fn in fns:
            fp = Path(dp) / fn
            hashes[fp.relative_to(root).as_posix()] = hashlib.sha256(fp.read_bytes()).hexdigest()
    return hashes


def test_takeout_inspect_and_extract(tmp_path: Path) -> None:
    out = generate_mock_takeout(tmp_path / "fixture", include_zip=True)
    rep_ext = inspect_path(out["extracted_takeout"])
    assert rep_ext["mode"] == "extracted"
    assert rep_ext["stats"]["photos"] >= 8
    assert rep_ext["stats"]["videos"] >= 4
    assert rep_ext["stats"]["albums"] == 2

    zip_dir = tmp_path / "zips"
    zip_dir.mkdir()
    out["zip_path"].rename(zip_dir / out["zip_path"].name)
    rep_zip = inspect_path(zip_dir)
    assert rep_zip["mode"] == "archives"
    assert len(rep_zip["archives"]) == 1

    extract_dest = tmp_path / "unzipped"
    res = extract_archives(zip_dir, extract_dest)
    assert res["extracted_files"] > 10
    assert (extract_dest / "Takeout" / "Google Photos" / "Sample City ").is_dir()


def test_stage1_dedup_quirks_and_readonly(tmp_path: Path, monkeypatch) -> None:
    out = generate_mock_takeout(tmp_path / "fixture", include_zip=False)
    takeout_gp = out["extracted_takeout"]
    before_hashes = _snapshot_tree_hashes(takeout_gp)

    data_dir = tmp_path / ".metube-data"
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("METUBE_CONFIG_PATH", str(cfg_path))
    cfg = MeTubeConfig(takeout_path=str(takeout_gp), data_dir=str(data_dir), drive_mount=str(tmp_path))
    save_config(cfg)

    db = get_db_manager()
    db.configure(data_dir, disconnected=False)
    pipe = IndexPipeline(db=db)
    pipe._run_stage1_scan(takeout_gp, data_dir)

    # Read-only guarantee: zero bytes changed inside Takeout
    after_hashes = _snapshot_tree_hashes(takeout_gp)
    assert before_hashes == after_hashes

    conn = db.get_conn()
    # Deduplication: truncated mountain photo + H.264 video appear in both Photos from YYYY and Trip to Mountains
    total_rows = conn.execute("SELECT COUNT(*) FROM media").fetchone()[0]
    assert total_rows == 16  # 8 photos + 1 motion companion + 4 videos + 3 special (Archive/Trash/Locked)

    # Check sidecar descriptions & timestamps resolved properly
    beach = conn.execute("SELECT * FROM media WHERE orig_filename = 'IMG_20220615_183000.jpg'").fetchone()
    assert beach is not None
    assert beach["orig_description"] == "Evening sunset at Sunny Coast beach"
    assert beach["is_favorite"] == 1
    assert beach["taken_at"] == 1655317800

    trunc = conn.execute("SELECT * FROM media WHERE orig_filename LIKE 'VERYLONGFILENAME%'").fetchone()
    assert trunc["orig_description"] == "Morning mountain trail"

    dup = conn.execute("SELECT * FROM media WHERE orig_filename = 'IMG_001(1).jpg'").fetchone()
    assert dup["orig_description"] == "Transposed duplicate json"

    edited = conn.execute("SELECT * FROM media WHERE orig_filename = 'IMG_002-edited.jpg'").fetchone()
    assert edited["orig_description"] == "Edited sidecar fallback"

    # JPEG inside .DNG detected accurately
    dng = conn.execute("SELECT * FROM media WHERE orig_filename = 'SAMPLE_RAW_01.DNG'").fetchone()
    assert dng["mime_type"] == "image/jpeg"

    # Motion Photo paired cleanly
    mp_img = conn.execute("SELECT * FROM media WHERE orig_filename = 'PXL_20230101_120000.MP.jpg'").fetchone()
    mp_vid = conn.execute("SELECT * FROM media WHERE orig_filename = 'PXL_20230101_120000.MP'").fetchone()
    assert mp_img["motion_video_id"] == mp_vid["id"]
    assert mp_vid["is_motion_companion"] == 1

    # Trailing space album folder preserved in rel_path, trimmed in title
    city_item = conn.execute("SELECT * FROM media WHERE orig_filename = 'CITY_20240101.png'").fetchone()
    assert city_item["rel_path"].startswith("Sample City /")
    alb_city = conn.execute("SELECT * FROM albums WHERE source_folder = 'Sample City '").fetchone()
    assert alb_city["title"] == "Sample City"

    # Special folders flagged
    assert conn.execute("SELECT in_trash FROM media WHERE orig_filename = 'TRASHED_01.jpg'").fetchone()[0] == 1
    assert conn.execute("SELECT is_locked FROM media WHERE orig_filename = 'LOCKED_01.jpg'").fetchone()[0] == 1
    assert conn.execute("SELECT is_archived FROM media WHERE orig_filename = 'ARCHIVED_01.jpg'").fetchone()[0] == 1

    db.safe_disconnect()
