"""Offline SCRFD + ArcFace ONNX Runtime face detection, embedding, and incremental clustering."""
from __future__ import annotations

import queue
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import onnxruntime as ort
from PIL import Image
from sklearn.cluster import AgglomerativeClustering

from backend.db.database import rebuild_fts_for_media
from backend.indexer.thumbnails import face_crop_path

# Standard InsightFace 112x112 5-point reference landmarks
ARCFACE_DST_112 = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float32,
)

DET_INPUT_SIZE = 640
DET_STRIDES = (8, 16, 32)
DET_NUM_ANCHORS = 2
MIN_DET_SCORE = 0.65
MIN_FACE_PX = 36
ASSIGN_NAMED_COSINE_THRESH = 0.58
CLUSTER_COSINE_DISTANCE_THRESH = 0.42  # cosine similarity >= 0.58


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_thresh: float = 0.4) -> list[int]:
    if len(boxes) == 0:
        return []
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        w = np.maximum(0.0, xx2 - xx1)
        h = np.maximum(0.0, yy2 - yy1)
        inter = w * h
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-12)
        inds = np.where(iou <= iou_thresh)[0]
        order = order[inds + 1]
    return keep


class FaceEmbedder:
    """Lazy-loaded ONNX Runtime SCRFD detector + ArcFace recognizer."""

    def __init__(self, ai_threads: int = 4) -> None:
        self._lock = threading.Lock()
        self._loaded_dir: Path | None = None
        self._session_pool: queue.Queue[tuple[ort.InferenceSession, ort.InferenceSession]] | None = None
        self._det_in_name: str = ""
        self._rec_in_name: str = ""
        self._threads = max(1, ai_threads)
        self._pool_size = 1
        self._anchor_cache: dict[tuple[int, int, int], np.ndarray] = {}

    def configure_runtime(self, threads: int, pool_size: int = 1) -> None:
        new_threads = max(1, threads)
        new_pool = max(1, pool_size)
        with self._lock:
            if new_threads != self._threads or new_pool != self._pool_size:
                self._threads = new_threads
                self._pool_size = new_pool
                self._loaded_dir = None
                self._session_pool = None

    def is_available(self, data_dir: Path | None) -> bool:
        if not data_dir:
            return False
        faces_dir = data_dir / "models" / "faces"
        return (faces_dir / "det.onnx").exists() and (faces_dir / "rec.onnx").exists()

    def _ensure_loaded(self, data_dir: Path) -> None:
        with self._lock:
            if self._loaded_dir == data_dir and self._session_pool is not None:
                return
            faces_dir = data_dir / "models" / "faces"
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = self._threads
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            opts.log_severity_level = 3
            pool: queue.Queue[tuple[ort.InferenceSession, ort.InferenceSession]] = queue.Queue()
            for _ in range(self._pool_size):
                det_sess = ort.InferenceSession(
                    str(faces_dir / "det.onnx"), sess_options=opts, providers=["CPUExecutionProvider"]
                )
                rec_sess = ort.InferenceSession(
                    str(faces_dir / "rec.onnx"), sess_options=opts, providers=["CPUExecutionProvider"]
                )
                pool.put((det_sess, rec_sess))
                if not self._det_in_name:
                    self._det_in_name = det_sess.get_inputs()[0].name
                    self._rec_in_name = rec_sess.get_inputs()[0].name
            self._session_pool = pool
            self._loaded_dir = data_dir

    def _anchor_centers(self, h: int, w: int, stride: int) -> np.ndarray:
        key = (h, w, stride)
        centers = self._anchor_cache.get(key)
        if centers is not None:
            return centers
        with self._lock:
            if key not in self._anchor_cache:
                ys, xs = np.mgrid[:h, :w]
                c = np.stack([xs, ys], axis=-1).reshape(-1, 2).astype(np.float32) * stride
                c = np.repeat(c, DET_NUM_ANCHORS, axis=0)
                self._anchor_cache[key] = c
            return self._anchor_cache[key]

    def detect_and_embed(self, data_dir: Path, img_rgb: np.ndarray) -> list[dict[str, Any]]:
        """Detect faces in an RGB uint8 numpy image, return normalized coords, crops & 512-d embeddings."""
        orig_h, orig_w = img_rgb.shape[:2]
        if orig_h < 40 or orig_w < 40:
            return []

        im_ratio = orig_h / orig_w
        if im_ratio > 1.0:
            new_h = DET_INPUT_SIZE
            new_w = max(1, int(new_h / im_ratio))
        else:
            new_w = DET_INPUT_SIZE
            new_h = max(1, int(new_w * im_ratio))
        det_scale = new_h / orig_h

        resized = cv2.resize(img_rgb, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
        canvas = np.zeros((DET_INPUT_SIZE, DET_INPUT_SIZE, 3), dtype=np.uint8)
        canvas[:new_h, :new_w, :] = resized

        blob = (canvas.astype(np.float32) - 127.5) / 128.0
        blob = np.transpose(blob, (2, 0, 1))[None, ...]

        self._ensure_loaded(data_dir)
        assert self._session_pool is not None
        det_sess, rec_sess = self._session_pool.get()
        pending_faces: list[tuple[float, float, float, float, float, np.ndarray]] = []
        rec_blobs: list[np.ndarray] = []
        embs_matrix: np.ndarray | None = None
        try:
            outputs = det_sess.run(None, {self._det_in_name: blob})

            # Group 9 SCRFD outputs by stride (3 scores, 3 bboxes, 3 keypoints)
            fmc = len(DET_STRIDES)
            all_boxes: list[np.ndarray] = []
            all_scores: list[np.ndarray] = []
            all_kps: list[np.ndarray] = []

            for idx, stride in enumerate(DET_STRIDES):
                scores = outputs[idx].reshape(-1)
                bbox_preds = outputs[idx + fmc].reshape(-1, 4) * stride
                kps_preds = outputs[idx + fmc * 2].reshape(-1, 10) * stride

                fh, fw = DET_INPUT_SIZE // stride, DET_INPUT_SIZE // stride
                centers = self._anchor_centers(fh, fw, stride)
                pos = np.where(scores >= MIN_DET_SCORE)[0]
                if pos.size == 0:
                    continue

                c = centers[pos]
                b = bbox_preds[pos]
                k = kps_preds[pos]

                x1 = c[:, 0] - b[:, 0]
                y1 = c[:, 1] - b[:, 1]
                x2 = c[:, 0] + b[:, 2]
                y2 = c[:, 1] + b[:, 3]
                boxes = np.stack([x1, y1, x2, y2], axis=-1) / det_scale

                kps = k.reshape(-1, 5, 2)
                kps[..., 0] = (c[:, 0:1] + kps[..., 0]) / det_scale
                kps[..., 1] = (c[:, 1:2] + kps[..., 1]) / det_scale

                all_boxes.append(boxes)
                all_scores.append(scores[pos])
                all_kps.append(kps)

            if not all_boxes:
                return []

            boxes_cat = np.concatenate(all_boxes, axis=0)
            scores_cat = np.concatenate(all_scores, axis=0)
            kps_cat = np.concatenate(all_kps, axis=0)
            keep = _nms(boxes_cat, scores_cat, iou_thresh=0.4)

            for i in keep:
                x1, y1, x2, y2 = boxes_cat[i]
                x1 = max(0.0, float(x1))
                y1 = max(0.0, float(y1))
                x2 = min(float(orig_w), float(x2))
                y2 = min(float(orig_h), float(y2))
                bw, bh = x2 - x1, y2 - y1
                if bw < MIN_FACE_PX or bh < MIN_FACE_PX:
                    continue

                kps = kps_cat[i].astype(np.float32)
                M, _ = cv2.estimateAffinePartial2D(kps, ARCFACE_DST_112, method=cv2.LMEDS)
                if M is None:
                    continue
                aligned = cv2.warpAffine(img_rgb, M, (112, 112), borderValue=0)
                rec_blob = (aligned.astype(np.float32) - 127.5) / 127.5
                rec_blob = np.transpose(rec_blob, (2, 0, 1))
                rec_blobs.append(rec_blob)
                pending_faces.append((x1, y1, x2, y2, float(scores_cat[i]), aligned))

            if not rec_blobs:
                return []

            try:
                batch_in = np.stack(rec_blobs, axis=0)
                raw_embs = rec_sess.run(None, {self._rec_in_name: batch_in})[0].astype(np.float32)
            except Exception:
                # Fallback to per-face inference if an ONNX model has a fixed batch=1 signature
                raw_embs = np.stack(
                    [rec_sess.run(None, {self._rec_in_name: rb[None, ...]})[0][0].astype(np.float32) for rb in rec_blobs],
                    axis=0,
                )
            norms = np.linalg.norm(raw_embs, axis=1, keepdims=True) + 1e-12
            embs_matrix = raw_embs / norms
        finally:
            self._session_pool.put((det_sess, rec_sess))

        results: list[dict[str, Any]] = []
        assert embs_matrix is not None
        for idx, (x1, y1, x2, y2, det_score, _) in enumerate(pending_faces):
            bw, bh = x2 - x1, y2 - y1
            pad_x, pad_y = bw * 0.25, bh * 0.25
            cx1 = max(0, int(x1 - pad_x))
            cy1 = max(0, int(y1 - pad_y))
            cx2 = min(orig_w, int(x2 + pad_x))
            cy2 = min(orig_h, int(y2 + pad_y))
            crop = Image.fromarray(img_rgb[cy1:cy2, cx1:cx2]).resize((160, 160), Image.Resampling.LANCZOS)

            results.append(
                {
                    "bbox_x": x1 / orig_w,
                    "bbox_y": y1 / orig_h,
                    "bbox_w": bw / orig_w,
                    "bbox_h": bh / orig_h,
                    "det_score": det_score,
                    "embedding": embs_matrix[idx],
                    "crop": crop,
                }
            )
        return results


class FaceVectorStore:
    """Manages <data_dir>/embeddings/face_f32.npy and incremental cosine clustering."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._data_dir: Path | None = None
        self._vectors: np.ndarray | None = None  # (M, 512) float32
        self._pending_vecs: list[np.ndarray] = []
        self._total_count: int = 0
        self._dirty: bool = False

    def configure(self, data_dir: Path | None) -> None:
        with self._lock:
            if data_dir != self._data_dir:
                self._data_dir = data_dir
                self._vectors = None
                self._pending_vecs = []
                self._total_count = 0
                self._dirty = False

    def _load(self) -> None:
        if self._data_dir is None:
            return
        self._pending_vecs = []
        vec_p = self._data_dir / "embeddings" / "face_f32.npy"
        if vec_p.exists():
            self._vectors = np.load(vec_p).astype(np.float32)
        else:
            self._vectors = np.zeros((0, 512), dtype=np.float32)
        self._total_count = len(self._vectors)

    def _materialize_locked(self) -> None:
        if not self._pending_vecs:
            return
        assert self._vectors is not None
        stacked = np.stack(self._pending_vecs, axis=0)
        self._vectors = np.concatenate([self._vectors, stacked], axis=0)
        self._pending_vecs.clear()

    def append_embedding(self, data_dir: Path, emb: np.ndarray) -> int:
        with self._lock:
            if self._data_dir != data_dir or self._vectors is None:
                self._data_dir = data_dir
                self._load()
            idx = self._total_count
            self._pending_vecs.append(emb.astype(np.float32))
            self._total_count += 1
            self._dirty = True
            return idx

    def save(self) -> None:
        with self._lock:
            self._materialize_locked()
            if not self._dirty or self._data_dir is None or self._vectors is None:
                return
            emb_dir = self._data_dir / "embeddings"
            emb_dir.mkdir(parents=True, exist_ok=True)
            tmp = emb_dir / "face_f32.tmp.npy"
            np.save(tmp, self._vectors)
            tmp.replace(emb_dir / "face_f32.npy")
            self._dirty = False

    def get_vectors(self, data_dir: Path) -> np.ndarray:
        with self._lock:
            if self._data_dir != data_dir or self._vectors is None:
                self._data_dir = data_dir
                self._load()
            self._materialize_locked()
            assert self._vectors is not None
            return self._vectors


def save_face_crop(data_dir: Path, face_id: int, crop: Image.Image) -> Path:
    p = face_crop_path(data_dir, face_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp.webp")
    crop.save(tmp, format="WEBP", quality=85, method=2)
    tmp.replace(p)
    return p


def recluster_faces(conn: sqlite3.Connection, vectors: np.ndarray) -> dict[str, int]:
    """Cluster unassigned / non-manually-overridden faces cleanly while preserving user names & merges."""
    if len(vectors) == 0:
        return {"assigned_to_existing": 0, "new_clusters": 0}

    now = int(time.time())
    # 1. Compute mean centroid for every existing person that has faces (prioritizing named or manual faces)
    rows = conn.execute(
        """
        SELECT f.id, f.media_id, f.person_id, f.embedding_idx, f.is_manual_override, p.name
        FROM faces f
        LEFT JOIN people p ON p.id = f.person_id
        ORDER BY f.id ASC
        """
    ).fetchall()

    if not rows:
        return {"assigned_to_existing": 0, "new_clusters": 0}

    person_embs: dict[int, list[np.ndarray]] = {}
    unassigned_rows: list[sqlite3.Row] = []
    touched_media: set[int] = set()

    for r in rows:
        emb_idx = int(r["embedding_idx"])
        if emb_idx < 0 or emb_idx >= len(vectors):
            continue
        vec = vectors[emb_idx]
        if r["person_id"] is not None and (r["is_manual_override"] == 1 or r["name"]):
            person_embs.setdefault(int(r["person_id"]), []).append(vec)
        elif r["person_id"] is None:
            unassigned_rows.append(r)

    # Compute normalized centroids for existing named/manual people
    person_ids: list[int] = []
    centroids_list: list[np.ndarray] = []
    for pid, embs in person_embs.items():
        c = np.mean(np.stack(embs, axis=0), axis=0)
        c /= np.linalg.norm(c) + 1e-12
        person_ids.append(pid)
        centroids_list.append(c)

    assigned_existing = 0
    still_unassigned: list[sqlite3.Row] = []

    if centroids_list:
        centroids = np.stack(centroids_list, axis=0)
        for r in unassigned_rows:
            vec = vectors[int(r["embedding_idx"])]
            sims = centroids @ vec
            best_i = int(np.argmax(sims))
            if float(sims[best_i]) >= ASSIGN_NAMED_COSINE_THRESH:
                conn.execute("UPDATE faces SET person_id = ? WHERE id = ?", (person_ids[best_i], r["id"]))
                touched_media.add(int(r["media_id"]))
                assigned_existing += 1
            else:
                still_unassigned.append(r)
    else:
        still_unassigned = unassigned_rows

    # 2. Cluster remaining unassigned faces using cosine AgglomerativeClustering
    new_clusters = 0
    if len(still_unassigned) == 1:
        r = still_unassigned[0]
        cur = conn.execute(
            "INSERT INTO people (name, cover_face_id, is_hidden, created_at) VALUES (NULL, ?, 0, ?)",
            (r["id"], now),
        )
        conn.execute("UPDATE faces SET person_id = ? WHERE id = ?", (cur.lastrowid, r["id"]))
        touched_media.add(int(r["media_id"]))
        new_clusters = 1
    elif len(still_unassigned) > 1:
        sub_vecs = np.stack([vectors[int(r["embedding_idx"])] for r in still_unassigned], axis=0)
        clustering = AgglomerativeClustering(
            n_clusters=None,
            metric="cosine",
            linkage="average",
            distance_threshold=CLUSTER_COSINE_DISTANCE_THRESH,
        )
        labels = clustering.fit_predict(sub_vecs)
        groups: dict[int, list[sqlite3.Row]] = {}
        for r, lbl in zip(still_unassigned, labels):
            groups.setdefault(int(lbl), []).append(r)
        for grp in groups.values():
            cover_fid = max(grp, key=lambda x: float(x["id"]))["id"]
            cur = conn.execute(
                "INSERT INTO people (name, cover_face_id, is_hidden, created_at) VALUES (NULL, ?, 0, ?)",
                (cover_fid, now),
            )
            pid = cur.lastrowid
            for r in grp:
                conn.execute("UPDATE faces SET person_id = ? WHERE id = ?", (pid, r["id"]))
                touched_media.add(int(r["media_id"]))
            new_clusters += 1

    # Sync FTS only for newly assigned media
    for mid in touched_media:
        rebuild_fts_for_media(conn, mid)

    return {"assigned_to_existing": assigned_existing, "new_clusters": new_clusters}


_face_embedder = FaceEmbedder()
_face_store = FaceVectorStore()


def get_face_embedder() -> FaceEmbedder:
    return _face_embedder


def get_face_store() -> FaceVectorStore:
    return _face_store
