"""Environment-backed application configuration."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path


def _parse_bool(name: str, default: bool) -> bool:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    normalized = raw_value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean")


def _parse_positive_float(name: str, default: float) -> float:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    try:
        value = float(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive number") from exc
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive number")
    return value


def _parse_non_negative_float(name: str, default: float) -> float:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    try:
        value = float(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a non-negative number") from exc
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a non-negative number")
    return value


def _parse_positive_int(name: str, default: int) -> int:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime settings loaded from environment variables.

    ``VWD_DATABASE_PATH`` may be absolute or relative to ``VWD_DATA_DIR``.
    """

    data_dir: Path
    database_path: Path
    app_name: str = "VPS Web Downloader"
    worker_enabled: bool = True
    worker_poll_interval: float = 1.0
    ffmpeg_location: Path | None = None
    job_ttl_minutes: float = 60.0
    cleanup_interval: float = 60.0
    max_queue_size: int = 10
    analyze_rate_limit_per_minute: int = 10
    job_rate_limit_per_minute: int = 5
    min_free_disk_gb: float = 1.0
    trust_proxy_headers: bool = False
    trusted_proxy_hosts: tuple[str, ...] = ("127.0.0.1", "::1")

    @classmethod
    def from_env(cls) -> Settings:
        data_dir = Path(os.getenv("VWD_DATA_DIR", "data")).expanduser().resolve()
        configured_database = Path(os.getenv("VWD_DATABASE_PATH", "downloads.sqlite3")).expanduser()
        if not configured_database.is_absolute():
            configured_database = data_dir / configured_database
        configured_ffmpeg = os.getenv("VWD_FFMPEG_LOCATION")
        trusted_proxy_hosts = tuple(
            host.strip()
            for host in os.getenv("VWD_TRUSTED_PROXY_HOSTS", "127.0.0.1,::1").split(",")
            if host.strip()
        )
        ffmpeg_location = (
            Path(configured_ffmpeg).expanduser().resolve()
            if configured_ffmpeg and configured_ffmpeg.strip()
            else None
        )
        return cls(
            data_dir=data_dir,
            database_path=configured_database.resolve(),
            app_name=os.getenv("VWD_APP_NAME", "VPS Web Downloader"),
            worker_enabled=_parse_bool("VWD_WORKER_ENABLED", True),
            worker_poll_interval=_parse_positive_float("VWD_WORKER_POLL_INTERVAL", 1.0),
            ffmpeg_location=ffmpeg_location,
            job_ttl_minutes=_parse_positive_float("VWD_JOB_TTL_MINUTES", 60.0),
            cleanup_interval=_parse_positive_float("VWD_CLEANUP_INTERVAL_SECONDS", 60.0),
            max_queue_size=_parse_positive_int("VWD_MAX_QUEUE_SIZE", 10),
            analyze_rate_limit_per_minute=_parse_positive_int(
                "VWD_ANALYZE_RATE_LIMIT_PER_MINUTE", 10
            ),
            job_rate_limit_per_minute=_parse_positive_int("VWD_JOB_RATE_LIMIT_PER_MINUTE", 5),
            min_free_disk_gb=_parse_non_negative_float("VWD_MIN_FREE_DISK_GB", 1.0),
            trust_proxy_headers=_parse_bool("VWD_TRUST_PROXY_HEADERS", False),
            trusted_proxy_hosts=trusted_proxy_hosts,
        )

    def ensure_data_dir(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
