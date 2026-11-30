"""Tests for incremental Google Photos Takeout zip ingestion."""
from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path

from PIL import Image

from backend.db.database import DatabaseManager
from backend.indexer.dedup import compute_fingerprint, compute_fingerprint_from_stream
from backend.indexer.ingest import discover_takeout_zips, ingest_takeout_zips
from backend.indexer.pipeline import IndexPipeline
from scripts.generate_mock_takeout import _make_image, _make_video, generate_mock_takeout


def test_stream_fingerprint_matches_file_fingerprint(tmp_path: Path) -> None:
    for size in (1024, 128 * 1024, 128 * 1024 + 17, 300 * 1024):
        f = tmp_path / f"blob_{size}.bin"
        payload = os.urandom(size)
        f.write_bytes(payload)
        fp_file, sz_file = compute_fingerprint(f)
        fp_stream, sz_stream = compute_fingerprint_from_stream(io.BytesIO(payload))
        assert (fp_file, sz_file) == (fp_stream, sz_stream) == (fp_file, size)


def test_incremental_ingest_dedup_split_sidecars_and_delete(tmp_path: Path) -> None:
    # 1. Seed existing external USB library via Stage 1
    out = generate_mock_takeout(tmp_path / "seed", include_zip=False)
    takeout_gp = out["extracted_takeout"]
    data_dir = tmp_path / ".metube-data"

    db = DatabaseManager()
    db.configure(data_dir, disconnected=False)
    IndexPipeline(db=db)._run_stage1_scan(takeout_gp, data_dir)

    conn = db.get_conn()
    initial_count = conn.execute("SELECT COUNT(*) FROM media").fetchone()[0]

    # 2. Prepare Downloads dir with:
    #    - unrelated other.zip (must NEVER be touched or deleted)
    #    - takeout-batch-001.zip: duplicate existing photo inside a BRAND-NEW album + brand-new photo + split-zip photo + collision photo
    #    - takeout-batch-002.zip: brand-new H.264 video + sidecar for split-zip photo + late sidecar for existing IMG_20220615_183000.jpg
    dl_dir = tmp_path / "Downloads"
    dl_dir.mkdir()
    other_zip = dl_dir / "other.zip"
    with zipfile.ZipFile(other_zip, "w") as zf:
        zf.writestr("hello.txt", "do not delete me")

    # Prepare temp assets to pack into zips
    assets = tmp_path / "assets"
    new_photo = assets / "NEW_20250101_120000.jpg"
    _make_image(new_photo, (640, 480), (10, 180, 120), "Brand New Photo 2025")
    split_photo = assets / "SPLIT_20250202_090000.jpg"
    _make_image(split_photo, (640, 480), (220, 100, 30), "Split Zip Photo")
    collision_photo = assets / "IMG_20220615_183000.jpg"  # Same filename as existing, DIFFERENT bytes!
    _make_image(collision_photo, (640, 480), (255, 0, 255), "Different Content Same Name")
    new_video = assets / "NEW_VID_20250303.mp4"
    _make_video(new_video, 5.0, 640, 360, codec="libx264")

    existing_beach = takeout_gp / "Photos from 2022" / "IMG_20220615_183000.jpg"

    z1 = dl_dir / "takeout-20261130T010000Z-001.zip"
    with zipfile.ZipFile(z1, "w") as zf:
        # Duplicate existing photo inside a brand-new album
        zf.write(existing_beach, "Takeout/Google Photos/Beach Throwback/IMG_20220615_183000.jpg")
        zf.writestr(
            "Takeout/Google Photos/Beach Throwback/metadata.json",
            json.dumps({"title": "Beach Throwback", "description": "Reconstructed album"}),
        )
        # Brand new photo + split photo (sidecar in z2!) + same-name different-content collision
        zf.write(new_photo, "Takeout/Google Photos/Photos from 2025/NEW_20250101_120000.jpg")
        zf.writestr(
            "Takeout/Google Photos/Photos from 2025/NEW_20250101_120000.jpg.supplemental-metadata.json",
            json.dumps({"description": "Fresh 2025 photo", "photoTakenTime": {"timestamp": "1735732800"}}),
        )
        zf.write(split_photo, "Takeout/Google Photos/Photos from 2025/SPLIT_20250202_090000.jpg")
        zf.write(collision_photo, "Takeout/Google Photos/Photos from 2022/IMG_20220615_183000.jpg")

    z2 = dl_dir / "takeout-20261130T010000Z-002.zip"
    with zipfile.ZipFile(z2, "w") as zf:
        # Sidecar for split_photo that was in z1
        zf.writestr(
            "Takeout/Google Photos/Photos from 2025/SPLIT_20250202_090000.jpg.supplemental-metadata.json",
            json.dumps({"description": "Sidecar from zip 2", "photoTakenTime": {"timestamp": "1738486800"}}),
        )
        # Brand new video
        zf.write(new_video, "Takeout/Google Photos/Photos from 2025/NEW_VID_20250303.mp4")
        zf.writestr(
            "Takeout/Google Photos/Photos from 2025/NEW_VID_20250303.mp4.supplemental-metadata.json",
            json.dumps({"description": "New 2025 video", "photoTakenTime": {"timestamp": "1740996000"}}),
        )

    assert discover_takeout_zips([dl_dir]) == [z1, z2]

    # 3. Dry run: zero DB/disk mutations, zips untouched
    dry = ingest_takeout_zips([dl_dir], takeout_gp, data_dir, db, delete_after=True, dry_run=True)
    assert dry["new_media"] == 4
    assert dry["skipped_duplicates"] == 1
    assert dry["deleted_zips"] == []
    assert z1.exists() and z2.exists() and other_zip.exists()
    assert conn.execute("SELECT COUNT(*) FROM media").fetchone()[0] == initial_count

    # 4. Real run with delete_after=True
    orig_beach_bytes = existing_beach.read_bytes()
    res = ingest_takeout_zips([dl_dir], takeout_gp, data_dir, db, delete_after=True, dry_run=False, run_thumbs=True)
    assert res["errors"] == 0
    assert res["new_media"] == 4
    assert res["skipped_duplicates"] == 1
    assert res["thumbs_generated"] == 4
    assert len(res["deleted_zips"]) == 2
    assert not z1.exists() and not z2.exists()
    assert other_zip.exists()

    # Original file was NOT overwritten by collision_photo!
    assert existing_beach.read_bytes() == orig_beach_bytes
    assert conn.execute("SELECT COUNT(*) FROM media").fetchone()[0] == initial_count + 4

    # Split-zip sidecar worked
    split_row = conn.execute("SELECT * FROM media WHERE orig_filename = 'SPLIT_20250202_090000.jpg'").fetchone()
    assert split_row["orig_description"] == "Sidecar from zip 2"
    assert split_row["taken_at"] == 1738486800

    # Duplicate photo was NOT copied to Beach Throwback/, yet album + link were created in DB!
    assert not (takeout_gp / "Beach Throwback" / "IMG_20220615_183000.jpg").exists()
    alb = conn.execute("SELECT * FROM albums WHERE title = 'Beach Throwback'").fetchone()
    assert alb is not None
    beach_row = conn.execute("SELECT id FROM media WHERE rel_path = 'Photos from 2022/IMG_20220615_183000.jpg'").fetchone()
    link = conn.execute(
        "SELECT 1 FROM album_media WHERE album_id = ? AND media_id = ?", (alb["id"], beach_row["id"])
    ).fetchone()
    assert link is not None

    # Disambiguated collision file exists and was indexed
    collision_row = conn.execute("SELECT * FROM media WHERE orig_filename LIKE 'IMG_20220615_183000__%.jpg'").fetchone()
    assert collision_row is not None
    assert (takeout_gp / collision_row["rel_path"]).exists()

    # New video got sprite_ready=1 & thumb_ready=1
    vid_row = conn.execute("SELECT * FROM media WHERE orig_filename = 'NEW_VID_20250303.mp4'").fetchone()
    assert vid_row["thumb_ready"] == 1 and vid_row["sprite_ready"] == 1

    # 5. Batch 2: late-arriving JSON sidecar for collision_photo (no media in zip)
    z3 = dl_dir / "takeout-20261130T020000Z-001.zip"
    # Give ARCHIVED_01.jpg (which had no sidecar in seed) a late-arriving sidecar
    with zipfile.ZipFile(z3, "w") as zf:
        zf.writestr(
            "Takeout/Google Photos/Archive/ARCHIVED_01.jpg.supplemental-metadata.json",
            json.dumps({"description": "Late sidecar description", "favorited": True}),
        )
    res3 = ingest_takeout_zips([dl_dir], takeout_gp, data_dir, db, delete_after=True)
    assert res3["errors"] == 0
    assert res3["sidecars_backfilled"] >= 1
    arch = conn.execute("SELECT * FROM media WHERE orig_filename = 'ARCHIVED_01.jpg'").fetchone()
    assert arch["orig_description"] == "Late sidecar description"
    assert arch["is_favorite"] == 1
    assert not z3.exists()

    db.safe_disconnect()
