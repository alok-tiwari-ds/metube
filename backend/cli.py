"""CLI entrypoint (`metube`) for inspecting, configuring, downloading models, indexing, and serving."""
from __future__ import annotations

import json
import signal
import time
from pathlib import Path

import click
import uvicorn

from backend.backup import backup_data_dir
from backend.config import (
    check_drive_status,
    discover_usb_candidates,
    infer_mount_point,
    load_config,
    save_config,
)
from backend.db.database import get_db_manager
from backend.indexer.ingest import ingest_takeout_zips
from backend.indexer.pipeline import get_pipeline
from backend.indexer.takeout_inspect import extract_archives, inspect_path
from backend.logs import prune_old_logs


@click.group()
def main() -> None:
    """MeTube — 100% offline Google Photos & Local YouTube."""


@main.command()
@click.argument("path", type=click.Path(path_type=Path))
def inspect(path: Path) -> None:
    """Read-only inspection of a USB path or Google Photos Takeout directory."""
    report = inspect_path(path)
    click.echo(json.dumps(report, indent=2))


@main.command()
@click.argument("archive_dir", type=click.Path(exists=True, path_type=Path))
@click.argument("dest_dir", type=click.Path(path_type=Path))
@click.option("--overwrite", is_flag=True, help="Re-extract even if target file already exists with same size.")
def extract(archive_dir: Path, dest_dir: Path, overwrite: bool) -> None:
    """Safely extract .zip/.tgz Takeout archives directly onto USB storage."""
    res = extract_archives(archive_dir, dest_dir, skip_existing=not overwrite)
    click.echo(json.dumps(res, indent=2))


@main.group()
def config() -> None:
    """View or update MeTube configuration."""


@config.command("show")
def config_show() -> None:
    cfg = load_config()
    click.echo(json.dumps({"config": cfg.to_dict(), "drive_status": check_drive_status(cfg)}, indent=2))


@config.command("discover")
def config_discover() -> None:
    click.echo(json.dumps({"candidates": discover_usb_candidates()}, indent=2))


@config.command("set")
@click.option("--takeout", type=str, default=None, help="Path to extracted Takeout/Google Photos directory.")
@click.option("--data-dir", type=str, default=None, help="Path to writable .metube-data directory on USB.")
@click.option("--backup-dir", type=str, default=None, help="Default rolling backup directory (e.g. on a second external drive).")
@click.option("--backup-keep", type=int, default=None, help="Maximum number of rolling backup snapshots to retain.")
@click.option("--log-ttl-days", type=int, default=None, help="Maximum days to retain logs (default 7).")
@click.option("--min-youtube-sec", type=float, default=None, help="Minimum duration in seconds for Local YouTube.")
@click.option("--ai-threads", type=int, default=None, help="CPU threads for ONNX Runtime AI indexing.")
@click.option("--face-model", type=click.Choice(["buffalo_l", "buffalo_s"]), default=None)
def config_set(
    takeout: str | None,
    data_dir: str | None,
    backup_dir: str | None,
    backup_keep: int | None,
    log_ttl_days: int | None,
    min_youtube_sec: float | None,
    ai_threads: int | None,
    face_model: str | None,
) -> None:
    cfg = load_config()
    if takeout is not None:
        cfg.takeout_path = takeout
        cfg.drive_mount = str(infer_mount_point(Path(takeout)))
    if data_dir is not None:
        cfg.data_dir = data_dir
    if backup_dir is not None:
        cfg.backup_dir = backup_dir
    if backup_keep is not None:
        cfg.backup_keep = max(1, backup_keep)
    if log_ttl_days is not None:
        cfg.log_ttl_days = max(1, log_ttl_days)
    if min_youtube_sec is not None:
        cfg.min_youtube_duration_sec = min_youtube_sec
    if ai_threads is not None:
        cfg.ai_threads = ai_threads
    if face_model is not None:
        cfg.face_model = face_model
    path = save_config(cfg)
    click.echo(f"Saved config to {path}")
    click.echo(json.dumps(cfg.to_dict(), indent=2))


@main.command("download-models")
@click.option("--data-dir", type=Path, default=None, help="Target .metube-data directory (defaults to configured data_dir).")
@click.option("--face-pack", type=click.Choice(["buffalo_l", "buffalo_s"]), default="buffalo_l")
@click.option("--force", is_flag=True)
def download_models(data_dir: Path | None, face_pack: str, force: bool) -> None:
    """One-time download of offline CLIP, Face, and GeoNames models onto USB storage."""
    from scripts.download_models import download_all_models

    target = data_dir
    if target is None:
        cfg = load_config()
        if not cfg.data_dir:
            raise click.ClickException("No --data-dir provided and none configured.")
        target = Path(cfg.data_dir)
    models_dir = download_all_models(target, face_pack=face_pack, force=force, log=click.echo)
    click.echo(f"All offline models ready in {models_dir}")


@main.command()
@click.option("--stage", type=click.Choice(["1", "2", "3", "scan", "thumbs", "ai", "all"]), default="all")
@click.option("--limit", type=int, default=None, help="Limit items processed (useful for smoke tests).")
def index(stage: str, limit: int | None) -> None:
    """Run the resumable Takeout indexer from the terminal."""
    cfg = load_config()
    status = check_drive_status(cfg)
    if not status["connected"] or not cfg.data_dir:
        raise click.ClickException(f"USB drive not connected or not configured: {status}")

    prune_old_logs(Path(cfg.data_dir), ttl_days=cfg.log_ttl_days)
    db = get_db_manager()
    db.configure(cfg.data_dir, disconnected=False)
    pipe = get_pipeline()

    def _on_sigterm(signum: int, frame: object) -> None:
        raise KeyboardInterrupt()

    prev_sigterm = signal.signal(signal.SIGTERM, _on_sigterm)
    pipe.start(stage=stage, limit=limit, cfg=cfg)
    try:
        while True:
            st = pipe.get_status()
            click.echo(
                f"[{st['stage']}] {st['processed']}/{st['total']} ({st['items_per_sec']} items/s) "
                f"err={st['errors']} {st['current_item'][:60]}"
            )
            if not st["running"]:
                break
            time.sleep(1.5)
    except KeyboardInterrupt:
        click.echo("\nStopping cleanly & saving checkpoints...")
        pipe.stop()
    finally:
        signal.signal(signal.SIGTERM, prev_sigterm)
        db.safe_disconnect()


@main.command()
@click.argument("sources", nargs=-1, type=click.Path(exists=True, path_type=Path))
@click.option("--delete-after", is_flag=True, help="Delete each processed takeout-*.zip only after 0-error ingestion.")
@click.option("--dry-run", is_flag=True, help="Inspect zips and report what is new vs duplicate without modifying anything.")
@click.option("--no-thumbs", is_flag=True, help="Skip immediate thumbnail & sprite generation for newly ingested items.")
def ingest(sources: tuple[Path, ...], delete_after: bool, dry_run: bool, no_thumbs: bool) -> None:
    """Incrementally ingest takeout-*.zip files (defaults to ~/Downloads) without duplicating existing media."""
    cfg = load_config()
    status = check_drive_status(cfg)
    if not status["connected"] or not cfg.takeout_path or not cfg.data_dir:
        raise click.ClickException(f"USB drive not connected or not configured: {status}")

    src_list = list(sources) if sources else [Path.home() / "Downloads"]
    prune_old_logs(Path(cfg.data_dir), ttl_days=cfg.log_ttl_days)
    db = get_db_manager()
    db.configure(cfg.data_dir, disconnected=False)
    try:
        summary = ingest_takeout_zips(
            src_list,
            Path(cfg.takeout_path),
            Path(cfg.data_dir),
            db,
            delete_after=delete_after,
            dry_run=dry_run,
            run_thumbs=not no_thumbs,
            log=click.echo,
        )
        click.echo(json.dumps(summary, indent=2))
        if summary["errors"] > 0:
            raise click.ClickException(f"Ingestion completed with {summary['errors']} errors (failed zips were preserved).")
    finally:
        db.safe_disconnect()


@main.command()
@click.argument("dest_dir", required=False, type=click.Path(path_type=Path), default=None)
@click.option("--data-dir", type=Path, default=None, help="Source .metube-data directory (defaults to configured data_dir).")
@click.option("--keep", type=int, default=None, help="Max rolling snapshots to keep (defaults to configured backup_keep, e.g. 2; 0=single dir).")
@click.option("--include-thumbs", is_flag=True, help="Also back up thumbs/, previews/, and sprites/.")
@click.option("--include-models", is_flag=True, help="Also back up downloaded ONNX/GeoNames models.")
def backup(dest_dir: Path | None, data_dir: Path | None, keep: int | None, include_thumbs: bool, include_models: bool) -> None:
    """Safely back up metube.db (online SQLite snapshot) + embeddings + faces."""
    cfg = load_config()
    target = data_dir or (Path(cfg.data_dir) if cfg.data_dir else None)
    if target is None:
        raise click.ClickException("No --data-dir provided and none configured.")

    dest = dest_dir or (Path(cfg.backup_dir) if cfg.backup_dir else None)
    if dest is None:
        raise click.ClickException("No DEST_DIR provided and no backup_dir configured.")

    effective_keep = cfg.backup_keep if keep is None else keep
    prune_old_logs(target, ttl_days=cfg.log_ttl_days)
    manifest = backup_data_dir(
        target,
        dest,
        include_thumbs=include_thumbs,
        include_models=include_models,
        keep=effective_keep,
        log=click.echo,
    )
    click.echo(json.dumps(manifest, indent=2))


@main.command("prune-logs")
@click.option("--ttl-days", type=int, default=None, help="Maximum age in days (defaults to configured log_ttl_days, 7).")
def prune_logs_cmd(ttl_days: int | None) -> None:
    """Prune *.log files and ingest_history.jsonl entries older than TTL days."""
    cfg = load_config()
    if not cfg.data_dir:
        raise click.ClickException("data_dir is not configured.")
    days = cfg.log_ttl_days if ttl_days is None else max(1, ttl_days)
    res = prune_old_logs(Path(cfg.data_dir), ttl_days=days)
    click.echo(json.dumps({"ttl_days": days, **res}, indent=2))


@main.command()
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8080, show_default=True, type=int)
@click.option("--reload", is_flag=True, default=False)
def serve(host: str, port: int, reload: bool) -> None:
    """Start the local offline MeTube server."""
    uvicorn.run("backend.main:app", host=host, port=port, reload=reload, log_level="info")


if __name__ == "__main__":
    main()
