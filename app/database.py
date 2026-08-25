"""Small, explicit SQLite connection and schema management layer."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS download_jobs (
    id TEXT PRIMARY KEY,
    source_url TEXT NOT NULL,
    media_type TEXT,
    quality TEXT,
    audio_format TEXT,
    is_playlist INTEGER NOT NULL DEFAULT 0 CHECK (is_playlist IN (0, 1)),
    status TEXT NOT NULL CHECK (
        status IN ('queued', 'preparing', 'downloading', 'processing', 'ready', 'error', 'expired')
    ),
    progress REAL NOT NULL DEFAULT 0 CHECK (progress >= 0 AND progress <= 100),
    message TEXT,
    result_path TEXT,
    result_name TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    expires_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_download_jobs_status ON download_jobs(status);
"""


class Database:
    """Owns a persistent SQLite database at a configurable filesystem path."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
