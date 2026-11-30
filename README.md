# MeTube — Offline Local Google Photos & Local YouTube

**MeTube** is a 100% offline web application for **Linux** that turns a Google Photos Takeout archive on an external USB drive into two unified local experiences:

1. **Local Google Photos (`/photos`)** — Virtualized timeline, Year/Month scrubber, "On This Day" memories, fullscreen Lightbox (`←`/`→`, `F` favorite, `I` info/edit drawer), Takeout & custom albums, Live/Motion Photo playback, offline reverse-geocoded Places, offline CLIP semantic visual search, and offline People/Face clustering.
2. **Local YouTube (`/youtube`, zero Shorts)** — Desktop YouTube UI dedicated to your Takeout videos (automatically excluding paired Live Photo clips and ultra-short `<4s` clips), animated sprite-sheet hover previews, seekbar scrub thumbnails, YouTube keyboard shortcuts, Watch History & resume playback, Playlists, Watch Later, Liked Videos, inline title/description/chapter editing, and smart "Up Next" recommendations.

Your Google Photos Takeout directory stays **100% read-only**. All generated thumbnails, video sprites, SQLite metadata, local edits, and AI models live in a separate writable folder (`.metube-data/`) on your external USB drive, keeping your internal SSD lean.

> **Supported OS:** **Linux only** (Ubuntu/Debian/Fedora/Arch x86_64). Windows and macOS are not supported.

---

## System Prerequisites (Linux)

Install the following system tools before setting up MeTube:

- **Python:** `3.11` or `3.12` *(recommended for prebuilt `onnxruntime` / `pillow-heif` wheels)*
- **Node.js & npm:** `Node.js 20+`
- **FFmpeg & FFprobe:** `ffmpeg` (includes `ffprobe`)
- **SQLite CLI:** `sqlite3` *(optional, for inspection)*
- **Python package manager:** [`uv`](https://docs.astral.sh/uv/) *(recommended)* or `pip` + `venv`

Example on Ubuntu / Debian:
```bash
sudo apt update
sudo apt install -y ffmpeg sqlite3 python3 python3-venv nodejs npm
```

---

## Installation & Build

Clone the repository and install Python + frontend dependencies:

```bash
git clone https://github.com/alok-tiwari-ds/metube.git
cd metube
```

### Option A: Using `uv` (Recommended)

```bash
uv sync --extra dev
```

### Option B: Using standard `venv` + `requirements.txt`

```bash
python3.12 -m venv .venv   # or python3.11 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
```

### Build the Offline Frontend Bundle

All fonts (`@fontsource/inter`) and icons (`lucide-react`) are bundled locally into `frontend/dist/` with zero external network calls:

```bash
cd frontend
npm install
npm run build
cd ..
```

---

## Initial Setup (External USB Drive)

### 1. Inspect or Extract Your Takeout (if still `.zip` / `.tgz`)

If your Takeout is still compressed in archives on the USB drive, inspect and extract it onto the USB drive first:

```bash
# Read-only inspection
uv run metube inspect /run/media/$USER/<drive>/<takeout_folder>

# Safe resumable extraction directly onto USB
uv run metube extract /run/media/$USER/<drive>/zips /run/media/$USER/<drive>/extracted
```

### 2. Configure Paths

Point MeTube at your extracted `Takeout/Google Photos` folder (read-only) and choose a writable `.metube-data` directory on the USB drive:

```bash
# Auto-discover mounted USB drives with Google Photos Takeouts
uv run metube config discover

# Save configuration
uv run metube config set \
  --takeout "/run/media/$USER/<drive>/Takeout/Google Photos" \
  --data-dir "/run/media/$USER/<drive>/.metube-data"
```

### 3. One-Time Offline AI Model Download

While connected to the internet, download the open-source ONNX models (CLIP ViT-B/32 quantized, InsightFace `buffalo_l` or `buffalo_s`, and GeoNames `cities15000`) directly onto your USB drive (~380 MB total). After this step, MeTube runs **100% offline**:

```bash
uv run metube download-models
# Or use the lighter/faster face model:
# uv run metube download-models --face-pack buffalo_s
```

---

## Running MeTube Offline

```bash
uv run metube serve
```

Open in your browser:
- **Local Google Photos:** `http://127.0.0.1:8080/photos`
- **Local YouTube (No Shorts):** `http://127.0.0.1:8080/youtube`
- **Settings / Indexer / People Manager:** `http://127.0.0.1:8080/settings`

*(If using `pip` + `.venv` without `uv`, activate `.venv/bin/activate` and run `metube ...` instead of `uv run metube ...`.)*

> **Before unplugging your USB drive:** Click **Safely Disconnect Drive** in `/settings` (or stop the server with `Ctrl+C`) so SQLite flushes its WAL cleanly.

---

## Indexing Your Library (3 Resumable Stages)

Indexing is split into **3 resumable stages** that strictly reuse previously extracted work on re-runs:

| Stage | What It Does | Command |
| :--- | :--- | :--- |
| **Stage 1 (`scan`)** | Scans Takeout, matches `.supplemental-metadata.json`, deduplicates albums, reads EXIF/FFprobe, reverse-geocodes GPS cities, builds SQLite + FTS5. **Both apps become usable right away.** | `uv run metube index --stage 1` |
| **Stage 2 (`thumbs`)** | Pre-generates WebP thumbnails, HEIC/DNG previews, video posters & YouTube seekbar sprite sheets (newest-first). | `uv run metube index --stage 2` |
| **Stage 3 (`ai`)** | Runs offline CLIP ViT-B/32 semantic search & InsightFace face detection/clustering on CPU (newest-first, crash-safe checkpoints). | `uv run metube index --stage 3` |

Run in the background at the lowest CPU and I/O priority so your desktop stays responsive:

```bash
nice -n 19 ionice -c 3 uv run metube index --stage 1
nice -n 19 ionice -c 3 bash -c 'uv run metube index --stage 2 && uv run metube index --stage 3'
```

You can also start, pause, resume, or stop any stage directly in the web UI at `/settings`.

> **Tuning tip:** Increase AI CPU threads (`uv run metube config set --ai-threads 7`) when running Stage 3 overnight.

---

## Rolling Backups (`metube backup`)

`metube.db` stores your manual edits (custom video titles, descriptions, tags, playlists, watch history, named/merged People) and links by row index to `embeddings/` and `faces/`. Configure a secondary drive/folder for rolling snapshots (keeping at most `N` snapshots, deleting the oldest automatically):

```bash
# Configure default backup folder & retention count (e.g. keep 2 snapshots)
uv run metube config set --backup-dir "/run/media/$USER/<backup_drive>/metube-backups" --backup-keep 2

# Run online SQLite backup + matched embeddings & face avatars (safe while running)
uv run metube backup

# Also include thumbnails, previews & video sprites:
uv run metube backup --include-thumbs
```

---

## Periodic Incremental Takeout Ingestion (`~/Downloads`)

If you later export new Google Photos Takeouts as batches of `takeout-*.zip` files into `~/Downloads`, use `metube ingest` (or `./scripts/ingest_takeout.sh`) to stream-fingerprint them against your existing library—extracting **only** new photos, videos, albums, and late-arriving sidecars without unpacking duplicates:

```bash
# 1. Dry-run preview (zero writes, zero deletions)
./scripts/ingest_takeout.sh --dry-run

# 2. Ingest ~/Downloads/takeout-*.zip (nice 19 / idle I/O), generate thumbs/sprites,
#    and delete each zip ONLY after 0-error ingestion
./scripts/ingest_takeout.sh

# Or ingest from a specific subfolder and keep zips:
./scripts/ingest_takeout.sh --keep-zips ~/Downloads/takeout_batch
```

*(Unrelated `.zip` files in `~/Downloads` are ignored. After ingesting new batches, run `uv run metube index --stage 3` whenever convenient to compute CLIP & Face AI embeddings for the new items.)*

---

## CLI Reference

| Command | Purpose |
| :--- | :--- |
| `uv run metube serve [--host 127.0.0.1] [--port 8080]` | Start the local offline web server |
| `uv run metube index --stage 1\|2\|3\|all [--limit N]` | Run or resume indexing |
| `uv run metube ingest [PATHS...] [--delete-after] [--dry-run]` | Incrementally ingest `takeout-*.zip` batches without duplicates |
| `uv run metube backup [DEST_DIR] [--keep 2] [--include-thumbs] [--include-models]` | Safe rolling online backup of `metube.db` + AI embeddings/faces |
| `uv run metube prune-logs [--ttl-days 7]` | Prune logs & ingestion history older than TTL days (runs automatically) |
| `uv run metube config show` | Show configured paths and USB drive status |
| `uv run metube config set ...` | Update Takeout, data, backup, log TTL, or AI settings |
| `uv run metube config discover` | Auto-detect Google Photos Takeout folders on mounted USB drives |
| `uv run metube inspect <path>` | Read-only inspection of an extracted Takeout or `.zip` archive directory |
| `uv run metube extract <zip_dir> <dest_dir>` | Safely extract `.zip`/`.tgz` Takeout archives directly onto USB |
| `uv run metube download-models [--face-pack buffalo_l\|buffalo_s]` | Download offline ONNX CLIP, InsightFace & GeoNames models onto USB |

---

## Keyboard Shortcuts

### Local Google Photos Lightbox (`/photos`)
- `←` / `→` — Previous / next item
- `Esc` — Close lightbox
- `F` — Toggle Favorite
- `I` — Toggle Info & caption/tag/album editor drawer

### Local YouTube Player (`/youtube/watch`)
- `Space` or `K` — Play / Pause
- `J` / `L` — Seek backward / forward 10 seconds
- `←` / `→` — Seek backward / forward 5 seconds
- `0`–`9` — Jump to 0%–90% of video
- `F` — Fullscreen
- `T` — Theatre mode
- `M` — Mute / Unmute
- `↑` / `↓` — Volume up / down
- `<` / `>` (`Shift+,` / `Shift+.`) — Decrease / increase playback speed

---

## Running Tests

```bash
uv run pytest -v
cd frontend && npm run typecheck
```
