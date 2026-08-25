"""Persistent download jobs and their lifecycle rules."""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from app.database import Database


class JobStatus(StrEnum):
    QUEUED = "queued"
    PREPARING = "preparing"
    DOWNLOADING = "downloading"
    PROCESSING = "processing"
    READY = "ready"
    ERROR = "error"
    EXPIRED = "expired"


ALLOWED_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.QUEUED: frozenset({JobStatus.PREPARING, JobStatus.ERROR}),
    JobStatus.PREPARING: frozenset({JobStatus.DOWNLOADING, JobStatus.ERROR}),
    JobStatus.DOWNLOADING: frozenset({JobStatus.PROCESSING, JobStatus.ERROR}),
    JobStatus.PROCESSING: frozenset({JobStatus.READY, JobStatus.ERROR}),
    JobStatus.READY: frozenset({JobStatus.EXPIRED}),
    JobStatus.ERROR: frozenset(),
    JobStatus.EXPIRED: frozenset(),
}


class InvalidJobTransition(ValueError):
    """Raised when a job lifecycle transition is not permitted."""


def validate_transition(current: JobStatus, target: JobStatus) -> None:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidJobTransition(f"Cannot transition job from {current.value} to {target.value}")


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class DownloadJob:
    id: str
    source_url: str
    media_type: str | None = None
    quality: str | None = None
    audio_format: str | None = None
    is_playlist: bool = False
    status: JobStatus = JobStatus.QUEUED
    progress: float | None = 0.0
    message: str | None = None
    result_path: str | None = None
    result_name: str | None = None
    error: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    expires_at: datetime | None = None


class JobRepository:
    """CRUD operations for ``DownloadJob`` with lifecycle enforcement."""

    _UPDATABLE_FIELDS = {field.name for field in fields(DownloadJob)} - {
        "id",
        "source_url",
        "created_at",
        "status",
    }

    def __init__(self, database: Database) -> None:
        self.database = database

    def create(
        self,
        source_url: str,
        *,
        media_type: str | None = None,
        quality: str | None = None,
        audio_format: str | None = None,
        is_playlist: bool = False,
    ) -> DownloadJob:
        job = DownloadJob(
            id=str(uuid4()),
            source_url=source_url,
            media_type=media_type,
            quality=quality,
            audio_format=audio_format,
            is_playlist=is_playlist,
            created_at=utc_now(),
        )
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO download_jobs (
                    id, source_url, media_type, quality, audio_format, is_playlist,
                    status, progress, message, result_path, result_name, error,
                    created_at, started_at, finished_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._to_values(job),
            )
        return job

    def get(self, job_id: str) -> DownloadJob | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM download_jobs WHERE id = ?", (job_id,)
            ).fetchone()
        return self._from_row(row) if row is not None else None

    def list_by_status(self, status: JobStatus) -> list[DownloadJob]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM download_jobs WHERE status = ? ORDER BY created_at, id",
                (status.value,),
            ).fetchall()
        return [self._from_row(row) for row in rows]

    def reserve_next(self) -> DownloadJob | None:
        """Atomically reserve the oldest queued job for the sequential worker."""

        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT id FROM download_jobs
                WHERE status = ?
                ORDER BY created_at, rowid
                LIMIT 1
                """,
                (JobStatus.QUEUED.value,),
            ).fetchone()
            if row is None:
                return None

            started_at = utc_now()
            cursor = connection.execute(
                """
                UPDATE download_jobs
                SET status = ?, started_at = ?, message = ?
                WHERE id = ? AND status = ?
                """,
                (
                    JobStatus.PREPARING.value,
                    started_at.isoformat(),
                    "Preparando",
                    row["id"],
                    JobStatus.QUEUED.value,
                ),
            )
            if cursor.rowcount != 1:
                return None
            reserved = connection.execute(
                "SELECT * FROM download_jobs WHERE id = ?", (row["id"],)
            ).fetchone()
            if reserved is None:  # pragma: no cover - guarded by the transaction
                raise KeyError(str(row["id"]))
            return self._from_row(reserved)

    def update(self, job_id: str, **changes: Any) -> DownloadJob:
        job = self._require(job_id)
        unknown = changes.keys() - self._UPDATABLE_FIELDS
        if unknown:
            raise ValueError(f"Fields cannot be updated: {', '.join(sorted(unknown))}")
        if "progress" in changes:
            if changes["progress"] is None:
                changes["progress"] = None
            else:
                progress = float(changes["progress"])
                if not 0 <= progress <= 100:
                    raise ValueError("progress must be between 0 and 100")
                changes["progress"] = progress
        updated = replace(job, **changes)
        self._persist(updated)
        return updated

    def transition(
        self,
        job_id: str,
        target: JobStatus,
        *,
        message: str | None = None,
        error: str | None = None,
    ) -> DownloadJob:
        job = self._require(job_id)
        validate_transition(job.status, target)
        changes: dict[str, Any] = {"status": target}
        now = utc_now()
        if target is JobStatus.PREPARING and job.started_at is None:
            changes["started_at"] = now
        if target in {JobStatus.READY, JobStatus.ERROR}:
            changes["finished_at"] = now
        if message is not None:
            changes["message"] = message
        if error is not None:
            changes["error"] = error
        updated = replace(job, **changes)
        self._persist(updated)
        return updated

    def _require(self, job_id: str) -> DownloadJob:
        job = self.get(job_id)
        if job is None:
            raise KeyError(job_id)
        return job

    def _persist(self, job: DownloadJob) -> None:
        with self.database.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE download_jobs SET
                    source_url = ?, media_type = ?, quality = ?, audio_format = ?,
                    is_playlist = ?, status = ?, progress = ?, message = ?,
                    result_path = ?, result_name = ?, error = ?, created_at = ?,
                    started_at = ?, finished_at = ?, expires_at = ?
                WHERE id = ?
                """,
                self._to_values(job)[1:] + (job.id,),
            )
            if cursor.rowcount != 1:
                raise KeyError(job.id)

    @staticmethod
    def _to_values(job: DownloadJob) -> tuple[Any, ...]:
        return (
            job.id,
            job.source_url,
            job.media_type,
            job.quality,
            job.audio_format,
            int(job.is_playlist),
            job.status.value,
            job.progress,
            job.message,
            job.result_path,
            job.result_name,
            job.error,
            job.created_at.isoformat(),
            job.started_at.isoformat() if job.started_at else None,
            job.finished_at.isoformat() if job.finished_at else None,
            job.expires_at.isoformat() if job.expires_at else None,
        )

    @staticmethod
    def _from_row(row: Any) -> DownloadJob:
        def parse_datetime(value: str | None) -> datetime | None:
            return datetime.fromisoformat(value) if value else None

        return DownloadJob(
            id=str(row["id"]),
            source_url=str(row["source_url"]),
            media_type=row["media_type"],
            quality=row["quality"],
            audio_format=row["audio_format"],
            is_playlist=bool(row["is_playlist"]),
            status=JobStatus(row["status"]),
            progress=float(row["progress"]) if row["progress"] is not None else None,
            message=row["message"],
            result_path=row["result_path"],
            result_name=row["result_name"],
            error=row["error"],
            created_at=datetime.fromisoformat(row["created_at"]),
            started_at=parse_datetime(row["started_at"]),
            finished_at=parse_datetime(row["finished_at"]),
            expires_at=parse_datetime(row["expires_at"]),
        )
