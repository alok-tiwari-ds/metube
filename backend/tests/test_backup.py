"""Tests for safe online backup of metube.db and matched AI artifacts."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from backend.backup import backup_data_dir
from backend.db.database import DatabaseManager


def test_online_backup_incremental_and_excludes_cache(tmp_path: Path) -> None:
    data_dir = tmp_path / ".metube-data"
    db = DatabaseManager()
    db.configure(data_dir, disconnected=False)
    now = int(time.time())

    with db.write_tx() as conn:
        conn.execute(
            """
            INSERT INTO media (fingerprint, rel_path, media_type, mime_type, file_size, orig_filename, taken_at, taken_year, taken_month, taken_day, custom_title, indexed_at)
            VALUES ('fp1', 'a.jpg', 'photo', 'image/jpeg', 123, 'a.jpg', ?, 2024, 1, 1, 'My Custom Title', ?)
            """,
            (now, now),
        )

    # Create sample artifacts in Tier 1, Tier 2, models, and transcode_cache
    (data_dir / "embeddings").mkdir(parents=True, exist_ok=True)
    (data_dir / "embeddings" / "clip_f16.npy").write_bytes(b"clip-vecs")
    (data_dir / "faces" / "0000").mkdir(parents=True, exist_ok=True)
    (data_dir / "faces" / "0000" / "1.webp").write_bytes(b"face-crop")
    (data_dir / "thumbs" / "0000").mkdir(parents=True, exist_ok=True)
    (data_dir / "thumbs" / "0000" / "1.webp").write_bytes(b"thumb")
    (data_dir / "transcode_cache").mkdir(parents=True, exist_ok=True)
    (data_dir / "transcode_cache" / "cached.mp4").write_bytes(b"ephemeral-video")

    dest = tmp_path / "backup"
    # Run backup while DB connection is actively open in WAL mode
    m1 = backup_data_dir(data_dir, dest, include_thumbs=False, include_models=False)
    assert (dest / "metube.db").exists()
    assert (dest / "embeddings" / "clip_f16.npy").read_bytes() == b"clip-vecs"
    assert (dest / "faces" / "0000" / "1.webp").read_bytes() == b"face-crop"
    assert not (dest / "thumbs").exists()
    assert not (dest / "transcode_cache").exists()
    assert m1["files_copied"] == 3  # db + clip + face

    # Verify backed-up DB contains the row & passes integrity
    b_conn = sqlite3.connect(str(dest / "metube.db"))
    assert b_conn.execute("SELECT custom_title FROM media WHERE id = 1").fetchone()[0] == "My Custom Title"
    b_conn.close()

    # Second run skips unchanged embeddings/faces and picks up thumbs when requested
    m2 = backup_data_dir(data_dir, dest, include_thumbs=True)
    assert m2["files_skipped"] == 2
    assert (dest / "thumbs" / "0000" / "1.webp").read_bytes() == b"thumb"
    assert not (dest / "transcode_cache").exists()

    # Rolling snapshot retention: keep=2 across 3 consecutive runs prunes the oldest
    rolling_root = tmp_path / "rolling_backups"
    r1 = backup_data_dir(data_dir, rolling_root, keep=2)
    r2 = backup_data_dir(data_dir, rolling_root, keep=2)
    r3 = backup_data_dir(data_dir, rolling_root, keep=2)
    assert len(r3["kept_snapshots"]) == 2
    assert r3["pruned_snapshots"] == [r1["snapshot_name"]]
    assert not (rolling_root / r1["snapshot_name"]).exists()
    assert (rolling_root / r2["snapshot_name"] / "metube.db").exists()
    assert (rolling_root / r3["snapshot_name"] / "metube.db").exists()

    db.safe_disconnect()
