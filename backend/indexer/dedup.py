"""Fast content fingerprinting for deduplicating media across Years and Albums."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import BinaryIO

CHUNK_SIZE = 64 * 1024  # 64 KB head + 64 KB tail


def compute_fingerprint(file_path: Path) -> tuple[str, int]:
    """Compute a fast fingerprint: sha256(size + head_64KB + tail_64KB).

    For files <= 128 KB, hashes the entire file.
    Returns (hex_digest, file_size).
    """
    size = file_path.stat().st_size
    h = hashlib.sha256()
    h.update(f"{size}:".encode("ascii"))
    with open(file_path, "rb") as fh:
        if size <= CHUNK_SIZE * 2:
            h.update(fh.read())
        else:
            h.update(fh.read(CHUNK_SIZE))
            fh.seek(size - CHUNK_SIZE)
            h.update(fh.read(CHUNK_SIZE))
    return h.hexdigest(), size


def compute_fingerprint_from_stream(stream: BinaryIO) -> tuple[str, int]:
    """Compute the identical fingerprint sequentially from a non-seekable stream (e.g. ZipExtFile) in ~128 KB RAM."""
    head = bytearray()
    tail = bytearray()
    total_size = 0

    while True:
        chunk = stream.read(CHUNK_SIZE)
        if not chunk:
            break
        total_size += len(chunk)
        if len(head) < CHUNK_SIZE * 2:
            need = CHUNK_SIZE * 2 - len(head)
            head.extend(chunk[:need])
        tail.extend(chunk)
        if len(tail) > CHUNK_SIZE:
            del tail[: len(tail) - CHUNK_SIZE]

    h = hashlib.sha256()
    h.update(f"{total_size}:".encode("ascii"))
    if total_size <= CHUNK_SIZE * 2:
        h.update(head)
    else:
        h.update(head[:CHUNK_SIZE])
        h.update(tail)
    return h.hexdigest(), total_size


def compute_full_sha256(file_path: Path) -> str:
    """Full SHA-256 used only when resolving a rare partial-fingerprint collision."""
    h = hashlib.sha256()
    with open(file_path, "rb") as fh:
        while True:
            buf = fh.read(1024 * 1024)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()
