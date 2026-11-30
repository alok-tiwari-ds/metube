"""Log retention helper enforcing a maximum TTL (default: 7 days) on MeTube logs."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


def prune_old_logs(data_dir: Path | None, ttl_days: int = 7) -> dict[str, int]:
    """Delete *.log files and ingest_history.jsonl entries older than `ttl_days` days."""
    result = {"deleted_log_files": 0, "pruned_history_entries": 0}
    if data_dir is None or not data_dir.exists() or not data_dir.is_dir():
        return result

    cutoff = time.time() - max(1, int(ttl_days)) * 86400

    for log_dir in (data_dir, data_dir / "logs"):
        if not log_dir.exists() or not log_dir.is_dir():
            continue
        for p in log_dir.glob("*.log"):
            if not p.is_file():
                continue
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)
                    result["deleted_log_files"] += 1
            except OSError:
                pass

    hist_path = data_dir / "ingest_history.jsonl"
    if hist_path.is_file():
        try:
            kept: list[str] = []
            pruned = 0
            for raw_line in hist_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    obj: dict[str, Any] = json.loads(line)
                    ts = float(obj.get("timestamp", 0))
                    if ts > 0 and ts < cutoff:
                        pruned += 1
                        continue
                except Exception:
                    pass
                kept.append(line)
            if pruned > 0:
                tmp = hist_path.with_name(hist_path.name + ".tmp")
                tmp.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
                tmp.replace(hist_path)
                result["pruned_history_entries"] = pruned
        except OSError:
            pass

    return result
