-- MeTube SQLite Schema (Photos + Local YouTube + Offline AI)

CREATE TABLE IF NOT EXISTS media (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint         TEXT NOT NULL UNIQUE,
    rel_path            TEXT NOT NULL,              -- Exact relative path inside Takeout root (READ-ONLY, never .strip())
    media_type          TEXT NOT NULL CHECK(media_type IN ('photo', 'video')),
    mime_type           TEXT NOT NULL,              -- Effective browser-facing or detected MIME
    file_size           INTEGER NOT NULL,
    width               INTEGER,
    height              INTEGER,
    duration_ms         INTEGER,                    -- Videos only
    fps                 REAL,
    video_codec         TEXT,
    audio_codec         TEXT,
    bitrate             INTEGER,
    rotation            INTEGER DEFAULT 0,
    browser_playable    INTEGER DEFAULT 1,
    is_motion_companion INTEGER DEFAULT 0,          -- Paired .MP / .COVER / <=4s live photo clip
    motion_video_id     INTEGER REFERENCES media(id) ON DELETE SET NULL,

    -- Original metadata (from Takeout JSON / EXIF / FFprobe)
    orig_filename       TEXT NOT NULL,
    taken_at            INTEGER NOT NULL,           -- Unix epoch seconds (UTC)
    taken_year          INTEGER NOT NULL,
    taken_month         INTEGER NOT NULL,
    taken_day           INTEGER NOT NULL,
    camera_make         TEXT,
    camera_model        TEXT,
    lat                 REAL,
    lng                 REAL,
    location_city       TEXT,
    location_region     TEXT,
    location_country    TEXT,
    orig_description    TEXT,

    -- Takeout special folder / state flags
    in_trash            INTEGER DEFAULT 0,
    is_locked           INTEGER DEFAULT 0,
    is_archived         INTEGER DEFAULT 0,

    -- Non-destructive user overrides (stored only in metube.db)
    custom_title        TEXT,
    custom_description  TEXT,
    is_favorite         INTEGER DEFAULT 0,
    is_hidden           INTEGER DEFAULT 0,

    -- Resumable indexing flags
    thumb_ready         INTEGER DEFAULT 0,
    sprite_ready        INTEGER DEFAULT 0,
    clip_indexed        INTEGER DEFAULT 0,
    faces_indexed       INTEGER DEFAULT 0,
    indexed_at          INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_media_taken ON media(taken_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_photos_timeline
    ON media(is_hidden, is_locked, in_trash, is_archived, is_motion_companion, taken_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_youtube_feed
    ON media(media_type, is_hidden, is_locked, in_trash, is_motion_companion, duration_ms, taken_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_year_month ON media(taken_year, taken_month, taken_day);
CREATE INDEX IF NOT EXISTS idx_media_location ON media(location_country, location_city);
CREATE INDEX IF NOT EXISTS idx_media_motion_video ON media(motion_video_id);

CREATE TABLE IF NOT EXISTS albums (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    title               TEXT NOT NULL,
    description         TEXT,
    source              TEXT NOT NULL CHECK(source IN ('takeout', 'custom')),
    source_folder       TEXT UNIQUE,
    cover_media_id      INTEGER REFERENCES media(id) ON DELETE SET NULL,
    created_at          INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS album_media (
    album_id            INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    media_id            INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    sort_order          INTEGER DEFAULT 0,
    PRIMARY KEY (album_id, media_id)
);
CREATE INDEX IF NOT EXISTS idx_album_media_media ON album_media(media_id);

CREATE TABLE IF NOT EXISTS playlists (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    title               TEXT NOT NULL,
    description         TEXT,
    system_type         TEXT UNIQUE,                -- 'watch_later', 'liked', NULL for custom
    created_at          INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS playlist_items (
    playlist_id         INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    media_id            INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    position            INTEGER NOT NULL,
    added_at            INTEGER NOT NULL,
    PRIMARY KEY (playlist_id, media_id)
);
CREATE INDEX IF NOT EXISTS idx_playlist_items_pos ON playlist_items(playlist_id, position);

CREATE TABLE IF NOT EXISTS watch_history (
    media_id            INTEGER PRIMARY KEY REFERENCES media(id) ON DELETE CASCADE,
    position_ms         INTEGER DEFAULT 0,
    completed           INTEGER DEFAULT 0,
    watch_count         INTEGER DEFAULT 1,
    last_watched_at     INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_watch_history_last ON watch_history(last_watched_at DESC);

CREATE TABLE IF NOT EXISTS tags (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS media_tags (
    media_id            INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    tag_id              INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (media_id, tag_id)
);

CREATE TABLE IF NOT EXISTS people (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT,
    cover_face_id       INTEGER,
    is_hidden           INTEGER DEFAULT 0,
    created_at          INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS faces (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    media_id            INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    person_id           INTEGER REFERENCES people(id) ON DELETE SET NULL,
    frame_ms            INTEGER DEFAULT 0,
    bbox_x              REAL NOT NULL,
    bbox_y              REAL NOT NULL,
    bbox_w              REAL NOT NULL,
    bbox_h              REAL NOT NULL,
    det_score           REAL NOT NULL,
    embedding_idx       INTEGER NOT NULL,
    is_manual_override  INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_faces_person ON faces(person_id);
CREATE INDEX IF NOT EXISTS idx_faces_media ON faces(media_id);

CREATE TABLE IF NOT EXISTS indexer_state (
    key                 TEXT PRIMARY KEY,
    value               TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scanned_files (
    rel_path            TEXT PRIMARY KEY,
    file_size           INTEGER NOT NULL,
    mtime_ns            INTEGER NOT NULL,
    fingerprint         TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS media_fts USING fts5(
    media_id UNINDEXED,
    title,
    description,
    filename,
    location,
    albums,
    people,
    tags,
    camera
);
