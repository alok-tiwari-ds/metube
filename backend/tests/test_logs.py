"""Tests for 7-day maximum log TTL pruning."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from backend.logs import prune_old_logs


def test_prune_old_logs_enforces_7_day_ttl(tmp_path: Path) -> None:
    data_dir = tmp_path / ".metube-data"
    logs_dir = data_dir / "logs"
    logs_dir.mkdir(parents=True)

    now = time.time()
    eight_days_ago = now - (8 * 86400)
    two_days_ago = now - (2 * 86400)

    old_log = data_dir / "stage1_index.log"
    old_log.write_text("old stage 1 log")
    os.utime(old_log, (eight_days_ago, eight_days_ago))

    old_nested = logs_dir / "old_nested.log"
    old_nested.write_text("old nested log")
    os.utime(old_nested, (eight_days_ago, eight_days_ago))

    recent_log = data_dir / "stage2_3_index.log"
    recent_log.write_text("recent log")
    os.utime(recent_log, (two_days_ago, two_days_ago))

    # Non-.log files like metube.db must NEVER be deleted
    db_file = data_dir / "metube.db"
    db_file.write_bytes(b"sqlite")
    os.utime(db_file, (eight_days_ago, eight_days_ago))

    hist = data_dir / "ingest_history.jsonl"
    hist.write_text(
        "\n".join(
            [
                json.dumps({"timestamp": int(eight_days_ago), "zips": ["old.zip"]}),
                json.dumps({"timestamp": int(two_days_ago), "zips": ["recent.zip"]}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    res = prune_old_logs(data_dir, ttl_days=7)
    assert res["deleted_log_files"] == 2
    assert res["pruned_history_entries"] == 1
    assert not old_log.exists()
    assert not old_nested.exists()
    assert recent_log.exists()
    assert db_file.exists()

    lines = [json.loads(l) for l in hist.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(lines) == 1
    assert lines[0]["zips"] == ["recent.zip"]
