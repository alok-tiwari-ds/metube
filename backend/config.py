"""Configuration and USB drive lifecycle management for MeTube."""
from __future__ import annotations

import getpass
import json
import os
import shutil
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "metube" / "config.json"


def get_config_path() -> Path:
    env_path = os.environ.get("METUBE_CONFIG_PATH")
    if env_path:
        return Path(env_path).expanduser()
    return DEFAULT_CONFIG_PATH


@dataclass
class MeTubeConfig:
    takeout_path: str | None = None
    data_dir: str | None = None
    drive_mount: str | None = None
    drive_uuid: str | None = None
    backup_dir: str | None = None
    backup_keep: int = 2
    log_ttl_days: int = 7
    min_youtube_duration_sec: float = 4.0
    hide_motion_photos_in_youtube: bool = True
    transcode_cache_max_gb: float = 5.0
    ai_threads: int = 4
    face_model: str = "buffalo_l"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MeTubeConfig":
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**valid)


_config_lock = threading.Lock()


def load_config() -> MeTubeConfig:
    path = get_config_path()
    with _config_lock:
        if not path.exists():
            return MeTubeConfig()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return MeTubeConfig.from_dict(raw)
        except Exception:
            return MeTubeConfig()


def save_config(cfg: MeTubeConfig) -> Path:
    path = get_config_path()
    with _config_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg.to_dict(), indent=2), encoding="utf-8")
        tmp.replace(path)
    return path


def infer_mount_point(target: Path) -> Path:
    """Walk upwards until reaching the filesystem mount boundary."""
    cur = target.resolve() if target.exists() else target
    while cur != cur.parent:
        if cur.exists() and os.path.ismount(cur):
            return cur
        cur = cur.parent
    return cur


def discover_usb_candidates() -> list[dict[str, Any]]:
    """Scan /run/media/$USER/* and /media/$USER/* for Google Photos Takeout dirs."""
    user = getpass.getuser()
    roots = [
        Path(f"/run/media/{user}"),
        Path(f"/media/{user}"),
        Path("/media"),
    ]
    candidates: list[dict[str, Any]] = []
    seen_takeouts: set[str] = set()

    for base in roots:
        if not base.exists() or not base.is_dir():
            continue
        try:
            mounts = list(base.iterdir())
        except OSError:
            continue
        for mount in mounts:
            if not mount.is_dir():
                continue
            # Check common locations inside the mounted drive
            search_patterns = [
                mount / "Takeout" / "Google Photos",
                mount / "Google Photos",
            ]
            # Also check backups/google_takeouts/*/Takeout/Google Photos
            gt_dir = mount / "backups" / "google_takeouts"
            if gt_dir.exists() and gt_dir.is_dir():
                try:
                    for sub in sorted(gt_dir.iterdir(), reverse=True):
                        if sub.is_dir():
                            search_patterns.append(sub / "Takeout" / "Google Photos")
                            search_patterns.append(sub / "Takeout" / "Takeout" / "Google Photos")
                except OSError:
                    pass

            for p in search_patterns:
                if p.exists() and p.is_dir():
                    key = str(p)
                    if key in seen_takeouts:
                        continue
                    seen_takeouts.add(key)
                    try:
                        usage = shutil.disk_usage(mount)
                        free_bytes = usage.free
                        total_bytes = usage.total
                    except OSError:
                        free_bytes = 0
                        total_bytes = 0
                    data_dir = mount / ".metube-data"
                    candidates.append(
                        {
                            "drive_name": mount.name,
                            "drive_mount": str(mount),
                            "takeout_path": key,
                            "suggested_data_dir": str(data_dir),
                            "has_existing_db": (data_dir / "metube.db").exists(),
                            "free_bytes": free_bytes,
                            "total_bytes": total_bytes,
                        }
                    )
    return candidates


def check_models_status(data_dir: Path | None) -> dict[str, Any]:
    if not data_dir or not data_dir.exists():
        return {"clip": False, "faces": False, "geonames": False, "all_ready": False}
    models_dir = data_dir / "models"
    clip_ok = (
        (models_dir / "clip" / "vision.onnx").exists()
        and (models_dir / "clip" / "text.onnx").exists()
        and (models_dir / "clip" / "vocab.json").exists()
    )
    faces_ok = (
        (models_dir / "faces" / "det.onnx").exists()
        and (models_dir / "faces" / "rec.onnx").exists()
    )
    geo_ok = (models_dir / "geonames" / "cities15000.txt").exists()
    return {
        "clip": clip_ok,
        "faces": faces_ok,
        "geonames": geo_ok,
        "all_ready": clip_ok and faces_ok and geo_ok,
    }


def check_drive_status(cfg: MeTubeConfig | None = None, disconnected_manually: bool = False) -> dict[str, Any]:
    cfg = cfg or load_config()
    if not cfg.takeout_path or not cfg.data_dir:
        return {
            "status": "unconfigured",
            "connected": False,
            "disconnected_manually": disconnected_manually,
            "takeout_path": cfg.takeout_path,
            "data_dir": cfg.data_dir,
            "drive_mount": cfg.drive_mount,
            "free_bytes": 0,
            "total_bytes": 0,
            "models": check_models_status(None),
        }

    takeout = Path(cfg.takeout_path)
    data_dir = Path(cfg.data_dir)
    if disconnected_manually:
        return {
            "status": "disconnected",
            "connected": False,
            "disconnected_manually": True,
            "takeout_path": cfg.takeout_path,
            "data_dir": cfg.data_dir,
            "drive_mount": cfg.drive_mount,
            "free_bytes": 0,
            "total_bytes": 0,
            "models": check_models_status(None),
        }

    takeout_ok = takeout.exists() and takeout.is_dir()
    # Ensure mount parent of data_dir actually exists (don't silently write to an unmounted /run/media path!)
    mount_path = Path(cfg.drive_mount) if cfg.drive_mount else infer_mount_point(takeout)
    mount_ok = mount_path.exists() and (os.path.ismount(mount_path) or takeout_ok)

    if not (takeout_ok and mount_ok):
        return {
            "status": "disconnected",
            "connected": False,
            "disconnected_manually": False,
            "takeout_path": cfg.takeout_path,
            "data_dir": cfg.data_dir,
            "drive_mount": str(mount_path),
            "free_bytes": 0,
            "total_bytes": 0,
            "models": check_models_status(None),
        }

    try:
        usage = shutil.disk_usage(mount_path)
        free_bytes, total_bytes = usage.free, usage.total
    except OSError:
        free_bytes, total_bytes = 0, 0

    return {
        "status": "connected",
        "connected": True,
        "disconnected_manually": False,
        "takeout_path": str(takeout),
        "data_dir": str(data_dir),
        "drive_mount": str(mount_path),
        "free_bytes": free_bytes,
        "total_bytes": total_bytes,
        "models": check_models_status(data_dir),
    }
