"""Thread-safe SQLite database manager with exFAT WAL fallback, FTS5 sync, and safe USB disconnect."""
from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class DatabaseNotReadyError(RuntimeError):
    """Raised when the USB drive / database is not connected."""


class DatabaseManager:
    """Manages SQLite connections to <data_dir>/metube.db cleanly across threads."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._write_lock = threading.RLock()
        self._data_dir: Path | None = None
        self._db_path: Path | None = None
        self._journal_mode: str = "wal"
        self._disconnected: bool = False
        self._local = threading.local()
        self._all_conns: set[sqlite3.Connection] = set()
        self._initialized_db_path: Path | None = None

    @property
    def db_path(self) -> Path | None:
        return self._db_path

    @property
    def data_dir(self) -> Path | None:
        return self._data_dir

    @property
    def is_disconnected(self) -> bool:
        return self._disconnected

    def configure(self, data_dir: Path | str | None, disconnected: bool = False) -> None:
        with self._lock:
            new_dir = Path(data_dir) if data_dir else None
            new_db = (new_dir / "metube.db") if new_dir else None
            if new_db != self._db_path or disconnected:
                self._close_all_connections()
                self._initialized_db_path = None
            self._data_dir = new_dir
            self._db_path = new_db
            self._disconnected = disconnected

    def _create_connection(self) -> sqlite3.Connection:
        if self._disconnected or not self._db_path or not self._data_dir:
            raise DatabaseNotReadyError("USB data directory is disconnected or unconfigured.")
        self._data_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self._db_path),
            timeout=30.0,
            check_same_thread=False,
            isolation_level=None,  # Explicit transaction control
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 15000;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        return conn

    def _ensure_initialized(self, conn: sqlite3.Connection) -> None:
        if self._initialized_db_path == self._db_path:
            return
        with self._write_lock:
            if self._initialized_db_path == self._db_path:
                return
            try:
                mode = conn.execute("PRAGMA journal_mode=WAL;").fetchone()[0]
                self._journal_mode = str(mode).lower()
            except sqlite3.OperationalError:
                mode = conn.execute("PRAGMA journal_mode=DELETE;").fetchone()[0]
                self._journal_mode = str(mode).lower()
            conn.execute("PRAGMA synchronous=NORMAL;")

            schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
            conn.executescript(schema_sql)

            now = int(time.time())
            conn.execute(
                """
                INSERT OR IGNORE INTO playlists (title, description, system_type, created_at)
                VALUES ('Watch Later', 'Videos saved to watch later', 'watch_later', ?)
                """,
                (now,),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO playlists (title, description, system_type, created_at)
                VALUES ('Liked Videos', 'Videos you liked in Local YouTube', 'liked', ?)
                """,
                (now,),
            )
            self._initialized_db_path = self._db_path

    def get_conn(self) -> sqlite3.Connection:
        if self._disconnected or not self._db_path:
            raise DatabaseNotReadyError("USB data directory is disconnected or unconfigured.")
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        bound_path: Path | None = getattr(self._local, "db_path", None)
        if conn is not None and bound_path == self._db_path:
            try:
                conn.execute("SELECT 1;")
                return conn
            except sqlite3.Error:
                self._discard_local_conn()

        with self._lock:
            conn = self._create_connection()
            self._all_conns.add(conn)
            self._local.conn = conn
            self._local.db_path = self._db_path
            self._ensure_initialized(conn)
            return conn

    def _discard_local_conn(self) -> None:
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None:
            with self._lock:
                self._all_conns.discard(conn)
            try:
                conn.close()
            except Exception:
                pass
        self._local.conn = None
        self._local.db_path = None

    def _close_all_connections(self) -> None:
        with self._lock:
            for c in list(self._all_conns):
                try:
                    c.close()
                except Exception:
                    pass
            self._all_conns.clear()
            self._local.conn = None
            self._local.db_path = None

    @contextmanager
    def write_tx(self) -> Iterator[sqlite3.Connection]:
        """Acquire serialized write lock and execute inside an explicit transaction."""
        with self._write_lock:
            conn = self.get_conn()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                yield conn
                conn.execute("COMMIT;")
            except Exception:
                try:
                    conn.execute("ROLLBACK;")
                except Exception:
                    pass
                raise

    def safe_disconnect(self) -> None:
        """Checkpoint WAL and close every SQLite handle so USB drive can be unmounted."""
        with self._lock, self._write_lock:
            self._disconnected = True
            if self._db_path and self._db_path.exists():
                for c in list(self._all_conns):
                    try:
                        c.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                        break
                    except Exception:
                        pass
            self._close_all_connections()
            self._initialized_db_path = None

    def reconnect(self, data_dir: Path | str | None = None) -> None:
        with self._lock:
            if data_dir is not None:
                self._data_dir = Path(data_dir)
                self._db_path = self._data_dir / "metube.db"
            self._disconnected = False
            self._initialized_db_path = None
        self.get_conn()

    def checkpoint(self) -> None:
        with self._write_lock:
            if self._disconnected or not self._db_path or not self._db_path.exists():
                return
            try:
                conn = self.get_conn()
                conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
            except Exception:
                pass


def rebuild_fts_for_media(conn: sqlite3.Connection, media_id: int) -> None:
    """Recompute and replace the FTS5 row for a single media item."""
    row = conn.execute(
        """
        SELECT id, orig_filename, orig_description, custom_title, custom_description,
               location_city, location_region, location_country, camera_make, camera_model,
               taken_year
        FROM media WHERE id = ?
        """,
        (media_id,),
    ).fetchone()
    conn.execute("DELETE FROM media_fts WHERE media_id = ?", (media_id,))
    if not row:
        return

    albums = [
        r[0]
        for r in conn.execute(
            """
            SELECT a.title FROM albums a
            JOIN album_media am ON am.album_id = a.id
            WHERE am.media_id = ?
            """,
            (media_id,),
        ).fetchall()
    ]
    people = [
        r[0]
        for r in conn.execute(
            """
            SELECT DISTINCT p.name FROM people p
            JOIN faces f ON f.person_id = p.id
            WHERE f.media_id = ? AND p.name IS NOT NULL AND p.is_hidden = 0
            """,
            (media_id,),
        ).fetchall()
    ]
    tags = [
        r[0]
        for r in conn.execute(
            """
            SELECT t.name FROM tags t
            JOIN media_tags mt ON mt.tag_id = t.id
            WHERE mt.media_id = ?
            """,
            (media_id,),
        ).fetchall()
    ]

    title = row["custom_title"] or ""
    description = row["custom_description"] if row["custom_description"] is not None else (row["orig_description"] or "")
    location_parts = [p for p in (row["location_city"], row["location_region"], row["location_country"]) if p]
    camera_parts = [p for p in (row["camera_make"], row["camera_model"]) if p]

    conn.execute(
        """
        INSERT INTO media_fts (media_id, title, description, filename, location, albums, people, tags, camera)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            media_id,
            title,
            description,
            row["orig_filename"] or "",
            " ".join(location_parts),
            " ".join(albums),
            " ".join(people),
            " ".join(tags),
            " ".join(camera_parts),
        ),
    )


def get_indexer_state(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM indexer_state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_indexer_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO indexer_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


_global_db = DatabaseManager()


def get_db_manager() -> DatabaseManager:
    return _global_db
