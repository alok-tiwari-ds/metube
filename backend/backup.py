"""Safe online SQLite + matched embeddings/artifacts backup with rolling snapshot retention."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


def _copy_dir_incremental(
    src_dir: Path,
    dst_dir: Path,
    stats: dict[str, int],
) -> None:
    if not src_dir.exists() or not src_dir.is_dir():
        return
    for root, _, files in os.walk(src_dir):
        rel_root = Path(root).relative_to(src_dir)
        target_root = dst_dir / rel_root
        target_root.mkdir(parents=True, exist_ok=True)
        for fn in files:
            low = fn.lower()
            if ".tmp" in low or low.endswith((".part", ".db-wal", ".db-shm")):
                continue
            src_f = Path(root) / fn
            dst_f = target_root / fn
            try:
                st = src_f.stat()
            except OSError:
                continue
            if dst_f.exists():
                try:
                    dst_st = dst_f.stat()
                    if dst_st.st_size == st.st_size and abs(dst_st.st_mtime - st.st_mtime) < 2.0:
                        stats["files_skipped"] += 1
                        stats["bytes_total"] += st.st_size
                        continue
                except OSError:
                    pass
            tmp_f = dst_f.with_name(dst_f.name + ".tmp")
            shutil.copy2(src_f, tmp_f)
            tmp_f.replace(dst_f)
            stats["files_copied"] += 1
            stats["bytes_copied"] += st.st_size
            stats["bytes_total"] += st.st_size


def _write_snapshot(
    data_dir: Path,
    target_dir: Path,
    include_thumbs: bool,
    include_models: bool,
    log: Callable[[str], None],
) -> dict[str, Any]:
    src_db = data_dir / "metube.db"
    if not src_db.exists():
        raise FileNotFoundError(f"Database not found: {src_db}")

    target_dir.mkdir(parents=True, exist_ok=True)
    tmp_db = target_dir / "metube.db.tmp"
    final_db = target_dir / "metube.db"
    tmp_db.unlink(missing_ok=True)

    log(f"Running online SQLite backup: {src_db} -> {final_db}")
    src_conn = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True, timeout=30.0)
    src_conn.execute("PRAGMA busy_timeout = 30000;")
    dst_conn = sqlite3.connect(str(tmp_db), timeout=30.0)
    try:
        src_conn.backup(dst_conn, pages=256, sleep=0.05)
        check = dst_conn.execute("PRAGMA quick_check;").fetchone()[0]
        if check != "ok":
            raise RuntimeError(f"Backup SQLite integrity check failed: {check}")
    finally:
        dst_conn.close()
        src_conn.close()

    tmp_db.replace(final_db)
    db_bytes = final_db.stat().st_size

    stats: dict[str, int] = {
        "files_copied": 1,
        "files_skipped": 0,
        "bytes_copied": db_bytes,
        "bytes_total": db_bytes,
    }

    tiers = ["embeddings", "faces"]
    if include_thumbs:
        tiers.extend(["thumbs", "previews", "sprites"])
    if include_models:
        tiers.append("models")

    for subdir in tiers:
        if (data_dir / subdir).exists():
            log(f"Syncing {subdir}/ ...")
            _copy_dir_incremental(data_dir / subdir, target_dir / subdir, stats)

    manifest = {
        "created_at": int(time.time()),
        "created_iso": datetime.now(timezone.utc).isoformat(),
        "source_data_dir": str(data_dir),
        "dest_dir": str(target_dir),
        "include_thumbs": include_thumbs,
        "include_models": include_models,
        "db_bytes": db_bytes,
        **stats,
    }
    manifest_tmp = target_dir / "backup_manifest.json.tmp"
    manifest_tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    manifest_tmp.replace(target_dir / "backup_manifest.json")
    return manifest


def _next_snapshot_name(dest_root: Path) -> str:
    stamp = datetime.now().strftime("snapshot-%Y%m%d-%H%M%S")
    if not (dest_root / stamp).exists() and not (dest_root / f"{stamp}.tmp").exists():
        return stamp
    idx = 1
    while (dest_root / f"{stamp}-{idx}").exists() or (dest_root / f"{stamp}-{idx}.tmp").exists():
        idx += 1
    return f"{stamp}-{idx}"


def backup_data_dir(
    data_dir: Path,
    dest_dir: Path,
    include_thumbs: bool = False,
    include_models: bool = False,
    keep: int | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Create a consistent snapshot of metube.db + matched embeddings/faces.

    If `keep` >= 1, creates a timestamped `snapshot-*` subdirectory inside `dest_dir`
    and prunes oldest `snapshot-*` directories so at most `keep` remain.
    If `keep` is None or <= 0, writes/updates directly in `dest_dir`.
    """
    if keep is None or keep <= 0:
        return _write_snapshot(data_dir, dest_dir, include_thumbs, include_models, log)

    dest_dir.mkdir(parents=True, exist_ok=True)
    snap_name = _next_snapshot_name(dest_dir)
    staging_dir = dest_dir / f"{snap_name}.tmp"
    final_dir = dest_dir / snap_name
    if staging_dir.exists():
        shutil.rmtree(staging_dir)

    try:
        manifest = _write_snapshot(data_dir, staging_dir, include_thumbs, include_models, log)
        staging_dir.replace(final_dir)
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    manifest["dest_dir"] = str(final_dir)
    manifest["snapshot_name"] = snap_name
    (final_dir / "backup_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    # Prune oldest completed snapshots so at most `keep` remain
    snapshots = sorted(
        (p for p in dest_dir.iterdir() if p.is_dir() and p.name.startswith("snapshot-") and not p.name.endswith(".tmp")),
        key=lambda p: p.name,
    )
    pruned: list[str] = []
    while len(snapshots) > keep:
        oldest = snapshots.pop(0)
        log(f"Removing oldest backup: {oldest.name}")
        shutil.rmtree(oldest)
        pruned.append(oldest.name)

    manifest["pruned_snapshots"] = pruned
    manifest["kept_snapshots"] = [p.name for p in snapshots]
    return manifest
