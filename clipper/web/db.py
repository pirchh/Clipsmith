"""SQLite storage for videos, clips, background tasks and settings.

All file paths are stored relative to DATA_DIR, so the data folder can be moved as a whole.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("CLIPPER_DATA", ROOT / "data")).resolve()
SOURCES_DIR = DATA_DIR / "sources"   # downloaded / uploaded source videos
WORK_DIR = DATA_DIR / "work"         # per-video transcript, picks, clips

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,          -- URL, or original filename for uploads
    kind        TEXT NOT NULL,          -- 'url' | 'upload'
    title       TEXT,
    status      TEXT NOT NULL,          -- queued | processing | ready | error
    stage       TEXT,                   -- download | transcribe | pick | render
    progress    REAL DEFAULT 0,
    error       TEXT,
    source_path TEXT,
    work_dir    TEXT,
    thumb_path  TEXT,
    duration    REAL,
    options     TEXT NOT NULL,          -- JSON
    created_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS clips (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id    INTEGER NOT NULL REFERENCES videos(id),
    n           INTEGER NOT NULL,
    start       REAL NOT NULL,
    end         REAL NOT NULL,
    title       TEXT NOT NULL,
    cover_text  TEXT,
    hook        TEXT,
    reason      TEXT,
    score       INTEGER,
    layout      TEXT DEFAULT 'auto',    -- requested layout
    layout_used TEXT,                   -- what auto resolved to
    banner      INTEGER DEFAULT 0,
    file_path   TEXT,
    cover_path  TEXT,
    status      TEXT DEFAULT 'new',     -- new (to review) | saved
    render      TEXT DEFAULT 'pending', -- pending | rendering | ready | error
    error       TEXT,
    posted_at   REAL,
    created_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,          -- process_video | render_clip | tiktok_upload
    video_id    INTEGER,
    clip_id     INTEGER,
    status      TEXT NOT NULL,          -- pending | running | done | error
    created_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

# Columns added after the first release: (table, column, definition). Added on startup if missing.
MIGRATIONS = [
    ("clips", "tiktok_status", "TEXT"),       # queued | uploading | processing | inbox | posted | error
    ("clips", "tiktok_publish_id", "TEXT"),
    ("clips", "tiktok_error", "TEXT"),
    ("clips", "tiktok_sent_at", "REAL"),
    ("clips", "caption", "TEXT"),             # TikTok post caption written by the picker
]
TIKTOK_FILE = DATA_DIR / "tiktok.json"      # TikTok app key/secret and tokens

DEFAULT_SETTINGS = {
    "picker": "claude",
    "claude_model": "opus",
    "ollama_model": "qwen3:14b",
    "ollama_host": "http://localhost:11434",
    "clips": 8,
    "min_len": 20,
    "max_len": 75,
    "layout": "auto",
    "banner": False,
    "context": "",
}

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        SOURCES_DIR.mkdir(exist_ok=True)
        WORK_DIR.mkdir(exist_ok=True)
        _conn = sqlite3.connect(DATA_DIR / "clipper.db", check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(SCHEMA)
        for table, col, decl in MIGRATIONS:
            have = {r[1] for r in _conn.execute(f"PRAGMA table_info({table})")}
            if col not in have:
                _conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    return _conn


def q(sql: str, args: tuple = ()) -> list[dict]:
    with _lock:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


def q1(sql: str, args: tuple = ()) -> dict | None:
    rows = q(sql, args)
    return rows[0] if rows else None


def ex(sql: str, args: tuple = ()) -> int:
    with _lock:
        cur = conn().execute(sql, args)
        return cur.lastrowid


def update(table: str, row_id: int, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    ex(f"UPDATE {table} SET {cols} WHERE id = ?", (*fields.values(), row_id))


def now() -> float:
    return time.time()


# --------------------------------------------------------------------------- paths


def rel(p: Path | str | None) -> str | None:
    if p is None:
        return None
    p = Path(p).resolve()
    try:
        return p.relative_to(DATA_DIR).as_posix()
    except ValueError:
        return str(p)


def absp(p: str | None) -> Path | None:
    if not p:
        return None
    path = Path(p)
    return path if path.is_absolute() else DATA_DIR / path


def inside_data(p: Path) -> bool:
    try:
        p.resolve().relative_to(DATA_DIR)
        return True
    except ValueError:
        return False


# --------------------------------------------------------------------------- settings


def get_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    for r in q("SELECT key, value FROM settings"):
        s[r["key"]] = json.loads(r["value"])
    return s


def set_settings(values: dict) -> dict:
    for k, v in values.items():
        if k in DEFAULT_SETTINGS:
            ex("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (k, json.dumps(v)))
    return get_settings()


# --------------------------------------------------------------------------- tasks


def enqueue(kind: str, video_id: int | None = None, clip_id: int | None = None) -> int:
    return ex("INSERT INTO tasks(kind, video_id, clip_id, status, created_at) VALUES(?, ?, ?, 'pending', ?)",
              (kind, video_id, clip_id, now()))


def next_task(kinds: tuple[str, ...]) -> dict | None:
    with _lock:
        marks = ",".join("?" * len(kinds))
        t = q1(f"SELECT * FROM tasks WHERE status = 'pending' AND kind IN ({marks}) ORDER BY id LIMIT 1", kinds)
        if t:
            update("tasks", t["id"], status="running")
        return t


def recover_after_restart() -> None:
    """Anything that was running when the app stopped goes back in the queue, except TikTok uploads,
    which are not resumable and might already have reached TikTok: those are marked as failed."""
    ex("UPDATE tasks SET status = 'error' WHERE status = 'running' AND kind = 'tiktok_upload'")
    ex("UPDATE clips SET tiktok_status = 'error', tiktok_error = 'The app stopped during the upload. Send it again.' "
       "WHERE tiktok_status = 'uploading'")
    ex("UPDATE tasks SET status = 'pending' WHERE status = 'running'")
    ex("UPDATE videos SET status = 'queued' WHERE status = 'processing'")
    ex("UPDATE clips SET render = 'pending' WHERE render = 'rendering'")
