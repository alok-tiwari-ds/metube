"""Media streaming helpers (HTTP 206 Range streaming & safe Takeout path resolution)."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import AsyncIterator

import aiofiles
from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

CHUNK_BYTES = 512 * 1024  # 512 KB streaming chunks
_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")


def resolve_takeout_file(takeout_root: Path, rel_path: str) -> Path:
    """Safely resolve a Takeout relative path (preventing directory traversal)."""
    root_res = takeout_root.resolve()
    full = (takeout_root / rel_path).resolve()
    if full != root_res and root_res not in full.parents:
        raise HTTPException(status_code=403, detail="Forbidden path")
    if not full.is_file():
        raise HTTPException(status_code=404, detail="Media file not found on drive")
    return full


async def _iter_file_range(path: Path, start: int, end: int) -> AsyncIterator[bytes]:
    remaining = end - start + 1
    async with aiofiles.open(path, "rb") as fh:
        await fh.seek(start)
        while remaining > 0:
            chunk = await fh.read(min(CHUNK_BYTES, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


async def stream_file_range(
    path: Path,
    request: Request,
    mime_type: str,
    cache_control: str = "private, max-age=3600",
) -> StreamingResponse:
    """Serve a local file with HTTP 206 Partial Content byte-range support."""
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    file_size = os.path.getsize(path)
    range_header = request.headers.get("range")

    if file_size == 0:
        return StreamingResponse(
            iter([b""]),
            status_code=200,
            media_type=mime_type,
            headers={"Accept-Ranges": "bytes", "Content-Length": "0", "Cache-Control": cache_control},
        )

    if range_header:
        m = _RANGE_RE.match(range_header.strip())
        if not m:
            raise HTTPException(status_code=416, detail="Invalid Range header")
        s_str, e_str = m.groups()
        if s_str == "" and e_str == "":
            raise HTTPException(status_code=416, detail="Empty Range header")
        if s_str == "":
            suffix_len = int(e_str)
            start = max(0, file_size - suffix_len)
            end = file_size - 1
        else:
            start = int(s_str)
            end = int(e_str) if e_str else file_size - 1

        if start >= file_size or end < start:
            raise HTTPException(
                status_code=416,
                detail="Range Not Satisfiable",
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        end = min(end, file_size - 1)
        length = end - start + 1
        return StreamingResponse(
            _iter_file_range(path, start, end),
            status_code=206,
            media_type=mime_type,
            headers={
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(length),
                "Cache-Control": cache_control,
            },
        )

    return StreamingResponse(
        _iter_file_range(path, 0, file_size - 1),
        status_code=200,
        media_type=mime_type,
        headers={
            "Accept-Ranges": "bytes",
            "Content-Length": str(file_size),
            "Cache-Control": cache_control,
        },
    )
