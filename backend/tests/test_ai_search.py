"""Tests for CLIP vector store, Face clustering, and People merge/split persistence."""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from backend.config import MeTubeConfig, save_config
from backend.db.database import get_db_manager
from backend.indexer.ai_clip import ClipVectorStore
from backend.indexer.ai_faces import FaceVectorStore, recluster_faces


def test_clip_vector_store_search_and_similarity(tmp_path: Path) -> None:
    data_dir = tmp_path / ".metube-data"
    store = ClipVectorStore()

    v1 = np.array([1.0, 0.0] + [0.0] * 510, dtype=np.float32)
    v2 = np.array([0.0, 1.0] + [0.0] * 510, dtype=np.float32)
    v3 = np.array([0.9, 0.1] + [0.0] * 510, dtype=np.float32)
    v3 /= np.linalg.norm(v3)

    store.add_vectors(data_dir, [(10, 0, v1), (20, 4000, v2), (20, 8000, v3)])
    store.save()

    # Reload cleanly from disk
    store2 = ClipVectorStore()
    hits = store2.search_by_vector(data_dir, v1, top_k=5)
    assert hits[0][0] == 10
    assert hits[1][0] == 20
    assert hits[1][2] == 8000  # Best matching frame_ms inside video 20!


def test_face_clustering_and_manual_override_persistence(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / ".metube-data"
    monkeypatch.setenv("METUBE_CONFIG_PATH", str(tmp_path / "config.json"))
    save_config(MeTubeConfig(takeout_path=str(tmp_path), data_dir=str(data_dir)))

    db = get_db_manager()
    db.configure(data_dir, disconnected=False)
    now = int(time.time())

    # Create 3 dummy media items and 4 face vectors (2 clusters: A and B)
    base_a = np.zeros(512, dtype=np.float32)
    base_a[0] = 1.0
    base_a2 = np.zeros(512, dtype=np.float32)
    base_a2[0] = 0.98
    base_a2[1] = 0.19
    base_a2 /= np.linalg.norm(base_a2)

    base_b = np.zeros(512, dtype=np.float32)
    base_b[10] = 1.0

    vectors = np.stack([base_a, base_a2, base_b], axis=0)

    with db.write_tx() as conn:
        for i in range(1, 4):
            conn.execute(
                """
                INSERT INTO media (fingerprint, rel_path, media_type, mime_type, file_size, orig_filename, taken_at, taken_year, taken_month, taken_day, indexed_at)
                VALUES (?, ?, 'photo', 'image/jpeg', 100, ?, ?, 2023, 5, 1, ?)
                """,
                (f"fp{i}", f"img{i}.jpg", f"img{i}.jpg", now, now),
            )
            conn.execute(
                """
                INSERT INTO faces (media_id, frame_ms, bbox_x, bbox_y, bbox_w, bbox_h, det_score, embedding_idx)
                VALUES (?, 0, 0.1, 0.1, 0.2, 0.2, 0.95, ?)
                """,
                (i, i - 1),
            )

        stats = recluster_faces(conn, vectors)
        assert stats["new_clusters"] == 2

        people = conn.execute("SELECT id FROM people ORDER BY id ASC").fetchall()
        assert len(people) == 2

        # Name cluster 1 "Alice" (sets manual override) and add a 4th matching face
        p1 = people[0]["id"]
        conn.execute("UPDATE people SET name = 'Alice' WHERE id = ?", (p1,))
        conn.execute("UPDATE faces SET is_manual_override = 1 WHERE person_id = ?", (p1,))

    base_a3 = base_a.copy()
    vectors2 = np.concatenate([vectors, base_a3[None, :]], axis=0)
    with db.write_tx() as conn:
        conn.execute(
            """
            INSERT INTO media (fingerprint, rel_path, media_type, mime_type, file_size, orig_filename, taken_at, taken_year, taken_month, taken_day, indexed_at)
            VALUES ('fp4', 'img4.jpg', 'photo', 'image/jpeg', 100, 'img4.jpg', ?, 2023, 5, 2, ?)
            """,
            (now, now),
        )
        conn.execute(
            "INSERT INTO faces (media_id, frame_ms, bbox_x, bbox_y, bbox_w, bbox_h, det_score, embedding_idx) VALUES (4, 0, 0.1, 0.1, 0.2, 0.2, 0.95, 3)"
        )
        stats2 = recluster_faces(conn, vectors2)
        assert stats2["assigned_to_existing"] == 1
        assigned_pid = conn.execute("SELECT person_id FROM faces WHERE media_id = 4").fetchone()[0]
        assert assigned_pid == p1

    db.safe_disconnect()


def test_buffered_clip_and_face_vector_stores_persist_across_multi_appends(tmp_path: Path) -> None:
    data_dir = tmp_path / ".metube-data"

    # Multi-append to ClipVectorStore before save(), then reload and search
    clip = ClipVectorStore()
    e1 = np.zeros(512, dtype=np.float32)
    e1[0] = 1.0
    e2 = np.zeros(512, dtype=np.float32)
    e2[1] = 1.0
    e3 = np.zeros(512, dtype=np.float32)
    e3[2] = 1.0
    clip.add_vectors(data_dir, [(1, 0, e1)])
    clip.add_vectors(data_dir, [(2, 0, e2), (3, 1500, e3)])
    assert clip.has_media(data_dir, 2)
    # Search before save() materializes buffered batches
    pre_hits = clip.search_by_vector(data_dir, e2, top_k=3)
    assert pre_hits[0][0] == 2
    clip.save()

    clip_reloaded = ClipVectorStore()
    post_hits = clip_reloaded.search_by_vector(data_dir, e3, top_k=3)
    assert post_hits[0][0] == 3
    assert post_hits[0][2] == 1500

    # Multi-append to FaceVectorStore before save(), verify monotonic indices and reload
    faces = FaceVectorStore()
    idx0 = faces.append_embedding(data_dir, e1)
    idx1 = faces.append_embedding(data_dir, e2)
    idx2 = faces.append_embedding(data_dir, e3)
    assert (idx0, idx1, idx2) == (0, 1, 2)
    faces.save()

    faces_reloaded = FaceVectorStore()
    idx3 = faces_reloaded.append_embedding(data_dir, e1)
    assert idx3 == 3
    vecs = faces_reloaded.get_vectors(data_dir)
    assert vecs.shape == (4, 512)
    assert np.allclose(vecs[1], e2, atol=1e-5)
    faces_reloaded.save()
