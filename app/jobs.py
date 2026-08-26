"""Persistent download jobs and their lifecycle rules."""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import uuid4

from app.capacity import QueueCapacityError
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
    playlist_total: int | None = None
    playlist_completed: int = 0
    playlist_failed: int = 0
    playlist_failure_summary: str | None = None


class JobRepository:
    """CRUD operations for ``DownloadJob`` with lifecycle enforcement."""

    _UPDATABLE_FIELDS = {field.name for field in fields(DownloadJob)} - {
        "id",
        "source_url",
        "created_at",
        "status",
    }

    def __init__(
        self,
        database: Database,
        *,
        ready_ttl: timedelta = timedelta(minutes=60),
    ) -> None:
        if ready_ttl.total_seconds() <= 0:
            raise ValueError("ready_ttl must be positive")
        self.database = database
        self.ready_ttl = ready_ttl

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
            self._insert(connection, job)
        return job

    def create_with_capacity(
        self,
        source_url: str,
        *,
        max_pending: int,
        media_type: str | None = None,
        quality: str | None = None,
        audio_format: str | None = None,
        is_playlist: bool = False,
    ) -> DownloadJob:
        """Atomically enforce global pending capacity and insert a queued job."""

        if max_pending <= 0:
            raise ValueError("max_pending must be positive")
        job = DownloadJob(
            id=str(uuid4()),
            source_url=source_url,
            media_type=media_type,
            quality=quality,
            audio_format=audio_format,
            is_playlist=is_playlist,
            created_at=utc_now(),
        )
        pending = tuple(
            status.value
            for status in (
                JobStatus.QUEUED,
                JobStatus.PREPARING,
                JobStatus.DOWNLOADING,
                JobStatus.PROCESSING,
            )
        )
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute(
                "SELECT COUNT(*) FROM download_jobs WHERE status IN (?, ?, ?, ?)", pending
            ).fetchone()[0]
            if int(count) >= max_pending:
                raise QueueCapacityError("configured pending-job capacity was reached")
            self._insert(connection, job)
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

    def list_all(self) -> list[DownloadJob]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM download_jobs ORDER BY created_at, rowid"
            ).fetchall()
        return [self._from_row(row) for row in rows]

    def list_ready_for_cleanup(self, now: datetime) -> list[DownloadJob]:
        """Return READY records whose configured expiry has elapsed."""

        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM download_jobs
                WHERE status = ? AND expires_at IS NOT NULL AND expires_at <= ?
                ORDER BY expires_at, rowid
                """,
                (JobStatus.READY.value, now.isoformat()),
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
        for name in ("playlist_total", "playlist_completed", "playlist_failed"):
            if name not in changes or changes[name] is None and name == "playlist_total":
                continue
            value = changes[name]
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        updated = replace(job, **changes)
        self._validate_playlist_summary(updated)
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
        if target is JobStatus.READY:
            changes["expires_at"] = now + self.ready_ttl
        if message is not None:
            changes["message"] = message
        if error is not None:
            changes["error"] = error
        updated = replace(job, **changes)
        self._persist(updated)
        return updated

    def requeue_interrupted(self) -> list[DownloadJob]:
        """Atomically return crash-interrupted jobs to the persistent FIFO queue."""

        interrupted = (
            JobStatus.PREPARING.value,
            JobStatus.DOWNLOADING.value,
            JobStatus.PROCESSING.value,
        )
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT * FROM download_jobs
                WHERE status IN (?, ?, ?)
                ORDER BY created_at, rowid
                """,
                interrupted,
            ).fetchall()
            ids = [str(row["id"]) for row in rows]
            if ids:
                placeholders = ", ".join("?" for _ in ids)
                connection.execute(
                    f"""
                    UPDATE download_jobs
                    SET status = ?, progress = 0, message = NULL, result_path = NULL,
                        result_name = NULL, error = NULL, started_at = NULL,
                        finished_at = NULL, expires_at = NULL
                    WHERE id IN ({placeholders})
                    """,  # noqa: S608 - placeholders are generated, never user input
                    (JobStatus.QUEUED.value, *ids),
                )
                recovered_rows = connection.execute(
                    f"SELECT * FROM download_jobs WHERE id IN ({placeholders}) "  # noqa: S608
                    "ORDER BY created_at, rowid",
                    ids,
                ).fetchall()
            else:
                recovered_rows = []
        return [self._from_row(row) for row in recovered_rows]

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
                    started_at = ?, finished_at = ?, expires_at = ?,
                    playlist_total = ?, playlist_completed = ?, playlist_failed = ?,
                    playlist_failure_summary = ?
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
            job.playlist_total,
            job.playlist_completed,
            job.playlist_failed,
            job.playlist_failure_summary,
        )

    def _insert(self, connection: Any, job: DownloadJob) -> None:
        connection.execute(
            """
            INSERT INTO download_jobs (
                id, source_url, media_type, quality, audio_format, is_playlist,
                status, progress, message, result_path, result_name, error,
                created_at, started_at, finished_at, expires_at,
                playlist_total, playlist_completed, playlist_failed,
                playlist_failure_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            self._to_values(job),
        )

    @staticmethod
    def _validate_playlist_summary(job: DownloadJob) -> None:
        if (
            job.playlist_total is not None
            and job.playlist_completed + job.playlist_failed > job.playlist_total
        ):
            raise ValueError("playlist item counts cannot exceed playlist_total")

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
            playlist_total=(
                int(row["playlist_total"]) if row["playlist_total"] is not None else None
            ),
            playlist_completed=int(row["playlist_completed"]),
            playlist_failed=int(row["playlist_failed"]),
            playlist_failure_summary=row["playlist_failure_summary"],
        )
