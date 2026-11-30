"""Tests verifying Stage 1, Stage 2, and Stage 3 reuse previously extracted data across re-runs."""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from backend.config import MeTubeConfig
from backend.db.database import DatabaseManager
from backend.indexer import ai_clip, pipeline as pipeline_mod
from backend.indexer.pipeline import IndexPipeline
from scripts.generate_mock_takeout import _make_image, generate_mock_takeout


def test_stage1_and_stage2_reuse_previous_work(tmp_path: Path, monkeypatch) -> None:
    out = generate_mock_takeout(tmp_path / "fixture", include_zip=False)
    takeout_gp = out["extracted_takeout"]
    data_dir = tmp_path / ".metube-data"

    db = DatabaseManager()
    db.configure(data_dir, disconnected=False)
    pipe = IndexPipeline(db=db)

    # Run initial Stage 1 & Stage 2
    pipe._run_stage1_scan(takeout_gp, data_dir)
    pipe._run_stage2_thumbs(takeout_gp, data_dir)
    conn = db.get_conn()
    initial_count = conn.execute("SELECT COUNT(*) FROM media").fetchone()[0]
    assert conn.execute("SELECT COUNT(*) FROM scanned_files").fetchone()[0] > 0

    # Spy on compute_fingerprint during Stage 1 re-run on unchanged Takeout
    fp_calls: list[str] = []
    orig_fp = pipeline_mod.compute_fingerprint

    def spy_fp(p: Path):
        fp_calls.append(p.name)
        return orig_fp(p)

    monkeypatch.setattr(pipeline_mod, "compute_fingerprint", spy_fp)
    pipe._run_stage1_scan(takeout_gp, data_dir)
    assert fp_calls == []  # Zero files re-hashed!

    # Add 1 new photo -> only that 1 file gets hashed
    extra = takeout_gp / "Photos from 2024" / "EXTRA_20240505.jpg"
    _make_image(extra, (400, 300), (10, 90, 200), "Extra")
    pipe._run_stage1_scan(takeout_gp, data_dir)
    assert fp_calls == ["EXTRA_20240505.jpg"]
    assert conn.execute("SELECT COUNT(*) FROM media").fetchone()[0] == initial_count + 1

    # Stage 2 reuse: reset DB flags while keeping generated files on disk, spy on generators
    with db.write_tx() as wconn:
        wconn.execute("UPDATE media SET thumb_ready = 0, sprite_ready = 0 WHERE orig_filename != 'EXTRA_20240505.jpg'")

    gen_calls: list[str] = []
    orig_photo_gen = pipeline_mod.generate_photo_thumb_and_preview
    orig_vid_poster = pipeline_mod.generate_video_poster
    orig_vid_sprite = pipeline_mod.generate_video_sprite

    monkeypatch.setattr(pipeline_mod, "generate_photo_thumb_and_preview", lambda *a, **kw: (gen_calls.append("p"), orig_photo_gen(*a, **kw))[1])
    monkeypatch.setattr(pipeline_mod, "generate_video_poster", lambda *a, **kw: (gen_calls.append("vp"), orig_vid_poster(*a, **kw))[1])
    monkeypatch.setattr(pipeline_mod, "generate_video_sprite", lambda *a, **kw: (gen_calls.append("vs"), orig_vid_sprite(*a, **kw))[1])

    pipe._run_stage2_thumbs(takeout_gp, data_dir)
    # Only EXTRA_20240505.jpg needed thumbnail generation; all existing thumbs & sprites were reused!
    assert gen_calls == ["p"]
    assert conn.execute("SELECT COUNT(*) FROM media WHERE thumb_ready = 0").fetchone()[0] == 0

    db.safe_disconnect()


def test_stage3_reuses_existing_clip_embeddings_and_commits_cleanly(tmp_path: Path, monkeypatch) -> None:
    takeout_gp = tmp_path / "Takeout" / "Google Photos"
    img_path = takeout_gp / "Photos from 2024" / "IMG_1.jpg"
    _make_image(img_path, (300, 300), (50, 120, 180), "Test CLIP")

    data_dir = tmp_path / ".metube-data"
    # Create dummy CLIP model files so is_available() is True
    clip_dir = data_dir / "models" / "clip"
    clip_dir.mkdir(parents=True, exist_ok=True)
    for fn in ("vision.onnx", "text.onnx", "vocab.json", "merges.txt"):
        (clip_dir / fn).write_bytes(b"dummy")

    db = DatabaseManager()
    db.configure(data_dir, disconnected=False)
    now = int(time.time())
    with db.write_tx() as wconn:
        wconn.execute(
            """
            INSERT INTO media (fingerprint, rel_path, media_type, mime_type, file_size, orig_filename, taken_at, taken_year, taken_month, taken_day, indexed_at)
            VALUES ('fp_clip_1', 'Photos from 2024/IMG_1.jpg', 'photo', 'image/jpeg', 100, 'IMG_1.jpg', ?, 2024, 1, 1, ?)
            """,
            (now, now),
        )

    # Pre-populate clip_f16.npy & clip_meta.npy for media_id=1 (simulating prior run before DB flag commit)
    store = ai_clip.get_clip_store()
    store.configure(data_dir)
    vec = np.ones(512, dtype=np.float32)
    vec /= np.linalg.norm(vec)
    store.add_vectors(data_dir, [(1, 0, vec)])
    store.save()

    encode_calls: list[int] = []
    monkeypatch.setattr(ai_clip.get_clip_embedder(), "encode_images", lambda *a, **kw: (encode_calls.append(1), np.ones((1, 512), dtype=np.float32))[1])

    pipe = IndexPipeline(db=db)
    pipe._run_stage3_ai(takeout_gp, data_dir, MeTubeConfig(takeout_path=str(takeout_gp), data_dir=str(data_dir)))

    # Should reuse existing embedding without calling encode_images or duplicating vector row!
    assert encode_calls == []
    assert db.get_conn().execute("SELECT clip_indexed FROM media WHERE id = 1").fetchone()[0] == 1
    assert len(np.load(data_dir / "embeddings" / "clip_meta.npy")) == 1

    db.safe_disconnect()
