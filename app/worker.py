"""Single-consumer worker for the persistent SQLite queue."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Protocol

from app.capacity import DiskSpaceGuard, InsufficientDiskError
from app.config import Settings
from app.downloader import DownloadPipeline
from app.errors import ErrorCode, classify_processing_exception, public_error
from app.jobs import DownloadJob, JobRepository, JobStatus

logger = logging.getLogger(__name__)


class StopEvent(Protocol):
    def is_set(self) -> bool: ...

    def wait(self, timeout: float | None = None) -> bool: ...


class JobProcessor(Protocol):
    def process(self, job: DownloadJob) -> DownloadJob: ...


class SequentialWorker:
    """Reserve and process at most one job at a time."""

    concurrency = 1

    def __init__(
        self,
        repository: JobRepository,
        pipeline: JobProcessor | DownloadPipeline,
        *,
        disk_guard: DiskSpaceGuard | None = None,
    ) -> None:
        self.repository = repository
        self.pipeline = pipeline
        self.disk_guard = disk_guard or self._default_disk_guard(pipeline)

    def run_once(self) -> bool:
        """Process the next FIFO job and report whether one was reserved."""

        job = self.repository.reserve_next()
        if job is None:
            return False
        try:
            if self.disk_guard is not None:
                self.disk_guard.ensure_available()
            self.pipeline.process(job)
        except InsufficientDiskError:
            logger.warning("Job %s rejected by the configured disk-space floor", job.id)
            error = public_error(ErrorCode.INSUFFICIENT_DISK)
            self._mark_error(job.id, error.code.value, error.message)
        except Exception as exc:
            logger.exception("Job %s failed", job.id)
            error = classify_processing_exception(exc)
            self._mark_error(job.id, error.code.value, error.message)
        return True

    def run_forever(self, stop_event: StopEvent, poll_interval: float = 1.0) -> None:
        """Run until requested to stop, waiting quietly when the queue is empty."""

        if poll_interval < 0:
            raise ValueError("poll_interval cannot be negative")
        while not stop_event.is_set():
            if not self.run_once():
                if hasattr(stop_event, "wait"):
                    stop_event.wait(poll_interval)
                elif poll_interval:
                    time.sleep(poll_interval)

    @staticmethod
    def _default_disk_guard(
        pipeline: JobProcessor | DownloadPipeline,
    ) -> DiskSpaceGuard | None:
        storage = getattr(pipeline, "storage", None)
        data_dir = getattr(storage, "data_dir", None)
        if not isinstance(data_dir, Path):
            return None
        settings = Settings.from_env()
        return DiskSpaceGuard.from_gigabytes(data_dir, settings.min_free_disk_gb)

    def _mark_error(self, job_id: str, error_code: str, message: str) -> None:
        try:
            current = self.repository.get(job_id)
            if current is not None and current.status in {
                JobStatus.PREPARING,
                JobStatus.DOWNLOADING,
                JobStatus.PROCESSING,
            }:
                self.repository.transition(
                    job_id,
                    JobStatus.ERROR,
                    message=message,
                    error=error_code,
                )
        except Exception:
            logger.exception("Could not persist error state for job %s", job_id)
