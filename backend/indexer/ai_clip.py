"""Offline CLIP ViT-B/32 ONNX Runtime encoder & vector search index."""
from __future__ import annotations

import html
import json
import queue
import re
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
from PIL import Image

CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32).reshape(1, 3, 1, 1)
CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32).reshape(1, 3, 1, 1)
CLIP_CONTEXT_LEN = 77


@lru_cache(maxsize=1)
def _bytes_to_unicode() -> dict[int, str]:
    bs = (
        list(range(ord("!"), ord("~") + 1))
        + list(range(ord("¡"), ord("¬") + 1))
        + list(range(ord("®"), ord("ÿ") + 1))
    )
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return dict(zip(bs, [chr(n) for n in cs]))


def _get_pairs(word: tuple[str, ...]) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    prev = word[0]
    for ch in word[1:]:
        pairs.add((prev, ch))
        prev = ch
    return pairs


class ClipBPETokenizer:
    """Zero-dependency OpenAI/CLIP BPE tokenizer using vocab.json + merges.txt."""

    def __init__(self, vocab_path: Path, merges_path: Path) -> None:
        self.byte_encoder = _bytes_to_unicode()
        self.encoder: dict[str, int] = json.loads(vocab_path.read_text(encoding="utf-8"))
        merges_lines = merges_path.read_text(encoding="utf-8").splitlines()[1 : 49152 - 256 - 2 + 1]
        merges = [tuple(line.split()) for line in merges_lines if line.strip()]
        self.bpe_ranks = dict(zip(merges, range(len(merges))))
        self.cache: dict[str, str] = {"<|startoftext|>": "<|startoftext|>", "<|endoftext|>": "<|endoftext|>"}
        self.pat = re.compile(
            r"""<\|startoftext\|>|<\|endoftext\|>|'s|'t|'re|'ve|'m|'ll|'d|[^\W\d_]+|[0-9]+|[^\s\w]+""",
            re.IGNORECASE,
        )
        self.sot_id = self.encoder.get("<|startoftext|>", 49406)
        self.eot_id = self.encoder.get("<|endoftext|>", 49407)

    def _bpe(self, token: str) -> str:
        if token in self.cache:
            return self.cache[token]
        word = tuple(token[:-1]) + (token[-1] + "</w>",)
        pairs = _get_pairs(word)
        if not pairs:
            return token + "</w>"
        while True:
            bigram = min(pairs, key=lambda p: self.bpe_ranks.get(p, float("inf")))
            if bigram not in self.bpe_ranks:
                break
            first, second = bigram
            new_word: list[str] = []
            i = 0
            while i < len(word):
                try:
                    j = word.index(first, i)
                    new_word.extend(word[i:j])
                    i = j
                except ValueError:
                    new_word.extend(word[i:])
                    break
                if word[i] == first and i < len(word) - 1 and word[i + 1] == second:
                    new_word.append(first + second)
                    i += 2
                else:
                    new_word.append(word[i])
                    i += 1
            word = tuple(new_word)
            if len(word) == 1:
                break
            pairs = _get_pairs(word)
        out = " ".join(word)
        self.cache[token] = out
        return out

    def encode(self, text: str, context_length: int = CLIP_CONTEXT_LEN) -> tuple[np.ndarray, np.ndarray]:
        cleaned = re.sub(r"\s+", " ", html.unescape(html.unescape(text))).strip().lower()
        tokens: list[int] = [self.sot_id]
        for tok in re.findall(self.pat, cleaned):
            encoded = "".join(self.byte_encoder[b] for b in tok.encode("utf-8"))
            for bpe_tok in self._bpe(encoded).split(" "):
                if bpe_tok in self.encoder:
                    tokens.append(self.encoder[bpe_tok])
        tokens = tokens[: context_length - 1]
        tokens.append(self.eot_id)

        input_ids = np.zeros((1, context_length), dtype=np.int64)
        attn_mask = np.zeros((1, context_length), dtype=np.int64)
        input_ids[0, : len(tokens)] = tokens
        attn_mask[0, : len(tokens)] = 1
        return input_ids, attn_mask


def preprocess_clip_image(img: Image.Image) -> np.ndarray:
    """Resize/center-crop PIL image to 224x224 normalized NCHW float32."""
    if img.mode != "RGB":
        img = img.convert("RGB")
    w, h = img.size
    if w < h:
        new_w, new_h = 224, max(224, int(round(h * (224 / w))))
    else:
        new_h, new_w = 224, max(224, int(round(w * (224 / h))))
    resized = img.resize((new_w, new_h), Image.Resampling.BICUBIC)
    left = (new_w - 224) // 2
    top = (new_h - 224) // 2
    cropped = resized.crop((left, top, left + 224, top + 224))
    arr = np.asarray(cropped, dtype=np.float32) / 255.0
    arr = np.transpose(arr, (2, 0, 1))[None, ...]  # 1, 3, 224, 224
    return (arr - CLIP_MEAN) / CLIP_STD


class ClipEmbedder:
    """Lazy-loaded ONNX Runtime CLIP ViT-B/32 vision + text embedder."""

    def __init__(self, ai_threads: int = 4) -> None:
        self._lock = threading.Lock()
        self._loaded_dir: Path | None = None
        self._text_loaded_dir: Path | None = None
        self._vision_pool: queue.Queue[ort.InferenceSession] | None = None
        self._vision_in_name: str = ""
        self._vision_out_name: str = ""
        self._text_sess: ort.InferenceSession | None = None
        self._tokenizer: ClipBPETokenizer | None = None
        self._threads = max(1, ai_threads)
        self._pool_size = 1

    def configure_runtime(self, threads: int, pool_size: int = 1) -> None:
        new_threads = max(1, threads)
        new_pool = max(1, pool_size)
        with self._lock:
            if new_threads != self._threads or new_pool != self._pool_size:
                self._threads = new_threads
                self._pool_size = new_pool
                self._loaded_dir = None
                self._vision_pool = None
                self._text_loaded_dir = None
                self._text_sess = None

    def is_available(self, data_dir: Path | None) -> bool:
        if not data_dir:
            return False
        clip_dir = data_dir / "models" / "clip"
        return (
            (clip_dir / "vision.onnx").exists()
            and (clip_dir / "text.onnx").exists()
            and (clip_dir / "vocab.json").exists()
            and (clip_dir / "merges.txt").exists()
        )

    def _make_session_options(self) -> ort.SessionOptions:
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = self._threads
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        opts.log_severity_level = 3
        return opts

    def _ensure_vision_loaded(self, data_dir: Path) -> None:
        with self._lock:
            if self._loaded_dir == data_dir and self._vision_pool is not None:
                return
            clip_dir = data_dir / "models" / "clip"
            opts = self._make_session_options()
            pool: queue.Queue[ort.InferenceSession] = queue.Queue()
            for _ in range(self._pool_size):
                sess = ort.InferenceSession(
                    str(clip_dir / "vision.onnx"), sess_options=opts, providers=["CPUExecutionProvider"]
                )
                pool.put(sess)
                if not self._vision_in_name:
                    self._vision_in_name = sess.get_inputs()[0].name
                    out_names = [o.name for o in sess.get_outputs()]
                    self._vision_out_name = "image_embeds" if "image_embeds" in out_names else out_names[0]
            self._vision_pool = pool
            self._loaded_dir = data_dir

    def _ensure_text_loaded(self, data_dir: Path) -> None:
        with self._lock:
            if self._text_loaded_dir == data_dir and self._text_sess is not None:
                return
            clip_dir = data_dir / "models" / "clip"
            opts = self._make_session_options()
            self._text_sess = ort.InferenceSession(
                str(clip_dir / "text.onnx"), sess_options=opts, providers=["CPUExecutionProvider"]
            )
            self._tokenizer = ClipBPETokenizer(clip_dir / "vocab.json", clip_dir / "merges.txt")
            self._text_loaded_dir = data_dir

    def encode_images(self, data_dir: Path, images: list[Image.Image]) -> np.ndarray:
        if not images:
            return np.zeros((0, 512), dtype=np.float32)
        batch = np.concatenate([preprocess_clip_image(im) for im in images], axis=0)
        self._ensure_vision_loaded(data_dir)
        assert self._vision_pool is not None
        sess = self._vision_pool.get()
        try:
            feats = sess.run([self._vision_out_name], {self._vision_in_name: batch})[0].astype(np.float32)
        finally:
            self._vision_pool.put(sess)
        norms = np.linalg.norm(feats, axis=1, keepdims=True) + 1e-12
        return feats / norms

    def encode_text(self, data_dir: Path, query: str) -> np.ndarray:
        self._ensure_text_loaded(data_dir)
        assert self._text_sess is not None and self._tokenizer is not None
        input_ids, attn_mask = self._tokenizer.encode(query)
        in_names = {i.name for i in self._text_sess.get_inputs()}
        feed: dict[str, Any] = {"input_ids": input_ids}
        if "attention_mask" in in_names:
            feed["attention_mask"] = attn_mask
        out_names = [o.name for o in self._text_sess.get_outputs()]
        target_out = "text_embeds" if "text_embeds" in out_names else out_names[0]
        feats = self._text_sess.run([target_out], feed)[0].astype(np.float32)
        norm = np.linalg.norm(feats, axis=1, keepdims=True) + 1e-12
        return (feats / norm)[0]


class ClipVectorStore:
    """In-memory float16 CLIP embedding matrix backed by <data_dir>/embeddings/clip_f16.npy."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._data_dir: Path | None = None
        self._vectors: np.ndarray | None = None   # (N, 512) float16
        self._meta: np.ndarray | None = None      # (N, 2) int64: [media_id, frame_ms]
        self._pending_vecs: list[np.ndarray] = []
        self._pending_meta: list[np.ndarray] = []
        self._media_ids: set[int] = set()
        self._dirty: bool = False

    def configure(self, data_dir: Path | None) -> None:
        with self._lock:
            if data_dir != self._data_dir:
                self._data_dir = data_dir
                self._vectors = None
                self._meta = None
                self._pending_vecs = []
                self._pending_meta = []
                self._media_ids = set()
                self._dirty = False

    def _load(self) -> None:
        if self._data_dir is None:
            return
        self._pending_vecs = []
        self._pending_meta = []
        emb_dir = self._data_dir / "embeddings"
        vec_p = emb_dir / "clip_f16.npy"
        meta_p = emb_dir / "clip_meta.npy"
        if vec_p.exists() and meta_p.exists():
            self._vectors = np.load(vec_p)
            self._meta = np.load(meta_p)
            self._media_ids = {int(x) for x in self._meta[:, 0]} if len(self._meta) > 0 else set()
        else:
            self._vectors = np.zeros((0, 512), dtype=np.float16)
            self._meta = np.zeros((0, 2), dtype=np.int64)
            self._media_ids = set()

    def _materialize_locked(self) -> None:
        if not self._pending_vecs:
            return
        assert self._vectors is not None and self._meta is not None
        self._vectors = np.concatenate([self._vectors, *self._pending_vecs], axis=0)
        self._meta = np.concatenate([self._meta, *self._pending_meta], axis=0)
        self._pending_vecs.clear()
        self._pending_meta.clear()

    def has_media(self, data_dir: Path, media_id: int) -> bool:
        with self._lock:
            if self._data_dir != data_dir or self._vectors is None:
                self._data_dir = data_dir
                self._load()
            return media_id in self._media_ids

    def add_vectors(self, data_dir: Path, entries: list[tuple[int, int, np.ndarray]]) -> None:
        """Append (media_id, frame_ms, norm_vec_512) rows."""
        if not entries:
            return
        with self._lock:
            if self._data_dir != data_dir or self._vectors is None:
                self._data_dir = data_dir
                self._load()
            new_vecs = np.stack([e[2].astype(np.float16) for e in entries], axis=0)
            new_meta = np.array([[e[0], e[1]] for e in entries], dtype=np.int64)
            self._pending_vecs.append(new_vecs)
            self._pending_meta.append(new_meta)
            self._media_ids.update(int(e[0]) for e in entries)
            self._dirty = True

    def save(self) -> None:
        with self._lock:
            self._materialize_locked()
            if not self._dirty or self._data_dir is None or self._vectors is None or self._meta is None:
                return
            emb_dir = self._data_dir / "embeddings"
            emb_dir.mkdir(parents=True, exist_ok=True)
            v_tmp = emb_dir / "clip_f16.tmp.npy"
            m_tmp = emb_dir / "clip_meta.tmp.npy"
            np.save(v_tmp, self._vectors)
            np.save(m_tmp, self._meta)
            v_tmp.replace(emb_dir / "clip_f16.npy")
            m_tmp.replace(emb_dir / "clip_meta.npy")
            self._dirty = False

    def search_by_vector(self, data_dir: Path, query_vec: np.ndarray, top_k: int = 80) -> list[tuple[int, float, int]]:
        """Return deduplicated top_k [(media_id, cosine_sim, best_frame_ms), ...]."""
        with self._lock:
            if self._data_dir != data_dir or self._vectors is None:
                self._data_dir = data_dir
                self._load()
            self._materialize_locked()
            if self._vectors is None or self._meta is None or len(self._vectors) == 0:
                return []
            # Fast matrix multiply in float32
            sims = self._vectors.astype(np.float32) @ query_vec.astype(np.float32)
            meta = self._meta

        # Aggregate max similarity per media_id
        order = np.argsort(-sims)
        best_by_media: dict[int, tuple[float, int]] = {}
        for idx in order:
            score = float(sims[idx])
            if score < 0.16 and len(best_by_media) >= 20:
                break
            mid = int(meta[idx, 0])
            fms = int(meta[idx, 1])
            if mid not in best_by_media:
                best_by_media[mid] = (score, fms)
                if len(best_by_media) >= top_k:
                    break
        return [(mid, sc, fms) for mid, (sc, fms) in best_by_media.items()]

    def similar_to_media(self, data_dir: Path, media_id: int, top_k: int = 20) -> list[tuple[int, float]]:
        """Find visually similar items using stored CLIP vectors (for Up Next ranking)."""
        with self._lock:
            if self._data_dir != data_dir or self._vectors is None:
                self._data_dir = data_dir
                self._load()
            self._materialize_locked()
            if self._vectors is None or self._meta is None or len(self._vectors) == 0:
                return []
            mask = self._meta[:, 0] == media_id
            if not np.any(mask):
                return []
            q = self._vectors[mask].astype(np.float32).mean(axis=0)
            q /= np.linalg.norm(q) + 1e-12
        hits = self.search_by_vector(data_dir, q, top_k=top_k + 1)
        return [(mid, sc) for mid, sc, _ in hits if mid != media_id][:top_k]


_clip_embedder = ClipEmbedder()
_clip_store = ClipVectorStore()


def get_clip_embedder() -> ClipEmbedder:
    return _clip_embedder


def get_clip_store() -> ClipVectorStore:
    return _clip_store
