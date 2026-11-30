"""FastAPI application entrypoint with strict 100% offline CSP headers and SPA static serving."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from backend.api import media, people, photos, search, system, youtube
from backend.api.deps import sync_db_with_config
from backend.db.database import get_db_manager
from backend.indexer.pipeline import get_pipeline
from backend.logs import prune_old_logs

FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"

OFFLINE_CSP = (
    "default-src 'self'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self';"
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    cfg, status = sync_db_with_config()
    if status.get("connected") and cfg.data_dir:
        try:
            prune_old_logs(Path(cfg.data_dir), ttl_days=cfg.log_ttl_days)
        except Exception:
            pass
    yield
    get_pipeline().stop(timeout=5.0)
    get_db_manager().safe_disconnect()


app = FastAPI(title="MeTube — Offline Google Photos & Local YouTube", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_offline_csp(request: Request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = OFFLINE_CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


app.include_router(system.router)
app.include_router(media.router)
app.include_router(photos.router)
app.include_router(youtube.router)
app.include_router(search.router)
app.include_router(people.router)


@app.get("/", include_in_schema=False)
def root_redirect():
    return RedirectResponse(url="/photos")


if FRONTEND_DIST.exists() and (FRONTEND_DIST / "index.html").exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str):
        # Never swallow /api/* 404s
        if full_path.startswith("api/"):
            return {"detail": "Not found"}
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
