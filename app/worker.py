"""Single-consumer worker for the persistent SQLite queue."""

from __future__ import annotations

import logging
import time
from typing import Protocol

from app.downloader import DownloadPipeline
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
        self, repository: JobRepository, pipeline: JobProcessor | DownloadPipeline
    ) -> None:
        self.repository = repository
        self.pipeline = pipeline

    def run_once(self) -> bool:
        """Process the next FIFO job and report whether one was reserved."""

        job = self.repository.reserve_next()
        if job is None:
            return False
        try:
            self.pipeline.process(job)
        except Exception:
            logger.exception("Job %s failed", job.id)
            self._mark_error(job.id)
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

    def _mark_error(self, job_id: str) -> None:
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
                    message="Falha no processamento",
                    error="media processing failed",
                )
        except Exception:
            logger.exception("Could not persist error state for job %s", job_id)
