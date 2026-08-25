"""Deterministic expiry cleanup and crash-restart recovery."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.jobs import JobRepository, JobStatus
from app.storage import JobStorage, StoragePathError

logger = logging.getLogger(__name__)

_INTERMEDIATE = {
    JobStatus.PREPARING,
    JobStatus.DOWNLOADING,
    JobStatus.PROCESSING,
}
_PART_SUFFIXES = {".part", ".ytdl", ".tmp", ".temp"}


@dataclass(frozen=True, slots=True)
class CleanupReport:
    expired_jobs: int = 0
    removed_directories: int = 0
    removed_orphans: int = 0
    removed_parts: int = 0


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    requeued_jobs: tuple[str, ...]
    removed_partial_directories: int
    valid_ready_jobs: tuple[str, ...]
    cleanup_eligible_jobs: tuple[str, ...]


class CleanupService:
    """Remove expired outputs without touching queued or executing jobs."""

    def __init__(
        self,
        repository: JobRepository,
        storage: JobStorage,
        *,
        orphan_grace: timedelta = timedelta(minutes=60),
    ) -> None:
        if orphan_grace.total_seconds() < 0:
            raise ValueError("orphan_grace cannot be negative")
        self.repository = repository
        self.storage = storage
        self.orphan_grace = orphan_grace

    def run_once(self, *, now: datetime | None = None) -> CleanupReport:
        current = now or datetime.now(UTC)
        jobs = {job.id: job for job in self.repository.list_all()}
        expired_jobs = 0
        removed_directories = 0
        removed_parts = 0

        for job in self.repository.list_ready_for_cleanup(current):
            try:
                removed_directories += int(self.storage.remove(job.id))
            except (OSError, StoragePathError):
                logger.exception("Could not remove expired storage for job %s", job.id)
                continue
            try:
                self.repository.transition(job.id, JobStatus.EXPIRED, message="Expirado")
            except Exception:
                # The directory is already gone. A later idempotent pass can
                # retry the state transition without touching another target.
                logger.exception("Could not persist expiry for job %s", job.id)
                continue
            expired_jobs += 1

        # A prior interrupted cleanup may have committed EXPIRED before its
        # directory disappeared. Retrying is safe and finishes that operation.
        for job in jobs.values():
            if job.status is JobStatus.EXPIRED:
                try:
                    removed_directories += int(self.storage.remove(job.id))
                except (OSError, StoragePathError):
                    logger.exception("Could not remove storage for expired job %s", job.id)

        terminal = {JobStatus.READY, JobStatus.ERROR, JobStatus.EXPIRED}
        for job in jobs.values():
            if job.status not in terminal:
                continue
            directory = self.storage.job_dir(job.id)
            try:
                if not directory.is_dir() or directory.is_symlink():
                    continue
                for candidate in directory.rglob("*"):
                    try:
                        is_abandoned = (
                            candidate.is_file()
                            and not candidate.is_symlink()
                            and candidate.suffix.casefold() in _PART_SUFFIXES
                        )
                        if is_abandoned:
                            candidate.unlink()
                    except OSError:
                        logger.exception("Could not remove abandoned partial file")
                    else:
                        if is_abandoned:
                            removed_parts += 1
            except OSError:
                logger.exception("Could not inspect partial files for job %s", job.id)

        cutoff = current - self.orphan_grace
        removed_orphans = 0
        try:
            orphan_directories = tuple(self.storage.iter_job_dirs())
        except (OSError, StoragePathError):
            logger.exception("Could not enumerate orphan storage")
            orphan_directories = ()
        for job_id, directory in orphan_directories:
            if job_id in jobs:
                continue
            try:
                modified = datetime.fromtimestamp(directory.stat().st_mtime, UTC)
                if modified <= cutoff and self.storage.remove(job_id):
                    removed_orphans += 1
            except (OSError, StoragePathError):
                logger.exception("Could not inspect or remove orphan storage %s", job_id)

        return CleanupReport(
            expired_jobs=expired_jobs,
            removed_directories=removed_directories,
            removed_orphans=removed_orphans,
            removed_parts=removed_parts,
        )


def recover_after_restart(
    repository: JobRepository,
    storage: JobStorage,
    *,
    now: datetime | None = None,
) -> RecoveryReport:
    """Restore a crash-safe startup state before the worker begins reserving jobs."""

    current = now or datetime.now(UTC)
    jobs = repository.list_all()
    interrupted = [job for job in jobs if job.status in _INTERMEDIATE]
    removed = 0
    for job in interrupted:
        removed += int(storage.remove(job.id))

    requeued = repository.requeue_interrupted()
    valid_ready: list[str] = []
    cleanup_eligible: list[str] = []
    for job in jobs:
        if job.status is not JobStatus.READY:
            continue
        if job.expires_at is not None and job.expires_at <= current:
            cleanup_eligible.append(job.id)
        if storage.result(job.id, job.result_path) is not None:
            valid_ready.append(job.id)

    return RecoveryReport(
        requeued_jobs=tuple(job.id for job in requeued),
        removed_partial_directories=removed,
        valid_ready_jobs=tuple(valid_ready),
        cleanup_eligible_jobs=tuple(cleanup_eligible),
    )
