"""Environment-backed application configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime settings loaded from environment variables.

    ``VWD_DATABASE_PATH`` may be absolute or relative to ``VWD_DATA_DIR``.
    """

    data_dir: Path
    database_path: Path
    app_name: str = "VPS Web Downloader"

    @classmethod
    def from_env(cls) -> Settings:
        data_dir = Path(os.getenv("VWD_DATA_DIR", "data")).expanduser().resolve()
        configured_database = Path(os.getenv("VWD_DATABASE_PATH", "downloads.sqlite3")).expanduser()
        if not configured_database.is_absolute():
            configured_database = data_dir / configured_database
        return cls(
            data_dir=data_dir,
            database_path=configured_database.resolve(),
            app_name=os.getenv("VWD_APP_NAME", "VPS Web Downloader"),
        )

    def ensure_data_dir(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
