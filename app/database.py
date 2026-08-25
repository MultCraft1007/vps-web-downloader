"""Small, explicit SQLite connection and schema management layer."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

CREATE_DOWNLOAD_JOBS_TABLE = """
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
    progress REAL DEFAULT 0 CHECK (progress IS NULL OR (progress >= 0 AND progress <= 100)),
    message TEXT,
    result_path TEXT,
    result_name TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    expires_at TEXT
)
"""

CREATE_STATUS_INDEX = "CREATE INDEX IF NOT EXISTS idx_download_jobs_status ON download_jobs(status)"

DOWNLOAD_JOB_COLUMNS = (
    "id, source_url, media_type, quality, audio_format, is_playlist, status, progress, "
    "message, result_path, result_name, error, created_at, started_at, finished_at, expires_at"
)


class Database:
    """Owns a persistent SQLite database at a configurable filesystem path."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            table_exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'download_jobs'"
            ).fetchone()
            if table_exists is None:
                connection.execute(CREATE_DOWNLOAD_JOBS_TABLE)
            elif self._progress_is_not_null(connection):
                self._migrate_nullable_progress(connection)
            connection.execute(CREATE_STATUS_INDEX)

    @staticmethod
    def _progress_is_not_null(connection: sqlite3.Connection) -> bool:
        columns = connection.execute("PRAGMA table_info(download_jobs)").fetchall()
        return any(row[1] == "progress" and bool(row[3]) for row in columns)

    @staticmethod
    def _migrate_nullable_progress(connection: sqlite3.Connection) -> None:
        """Rebuild the v1 table so unknown download progress can be stored as NULL."""

        connection.execute("DROP INDEX IF EXISTS idx_download_jobs_status")
        connection.execute("ALTER TABLE download_jobs RENAME TO download_jobs_legacy_progress")
        connection.execute(CREATE_DOWNLOAD_JOBS_TABLE)
        connection.execute(
            f"INSERT INTO download_jobs ({DOWNLOAD_JOB_COLUMNS}) "  # noqa: S608
            f"SELECT {DOWNLOAD_JOB_COLUMNS} FROM download_jobs_legacy_progress"
        )
        connection.execute("DROP TABLE download_jobs_legacy_progress")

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
