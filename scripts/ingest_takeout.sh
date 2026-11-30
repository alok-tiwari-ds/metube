#!/usr/bin/env bash
set -euo pipefail

# Incremental Google Photos Takeout zip ingestion wrapper for MeTube.
# Default: scans ~/Downloads for takeout-*.zip, ingests only new items onto
# your external USB drive (never duplicating existing photos/videos), generates thumbnails &
# YouTube sprites for new items, and deletes processed zips ONLY if 0 errors occur.
#
# Usage:
#   ./scripts/ingest_takeout.sh                  # Ingest ~/Downloads/takeout-*.zip & delete on success
#   ./scripts/ingest_takeout.sh --dry-run        # Preview only (no writes, no deletions)
#   ./scripts/ingest_takeout.sh --keep-zips      # Ingest without deleting zips
#   ./scripts/ingest_takeout.sh ~/Downloads/batch2

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

DELETE_FLAG="--delete-after"
ARGS=()
for arg in "$@"; do
  if [[ "$arg" == "--keep-zips" ]]; then
    DELETE_FLAG=""
  elif [[ "$arg" == "--dry-run" ]]; then
    DELETE_FLAG=""
    ARGS+=("$arg")
  else
    ARGS+=("$arg")
  fi
done

cd "$REPO_DIR"
if command -v ionice >/dev/null 2>&1; then
  exec nice -n 19 ionice -c 3 uv run metube ingest $DELETE_FLAG "${ARGS[@]}"
else
  exec nice -n 19 uv run metube ingest $DELETE_FLAG "${ARGS[@]}"
fi
