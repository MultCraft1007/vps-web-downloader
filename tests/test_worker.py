from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from yt_dlp.utils import DownloadError

import app.downloader as downloader_module
from app.database import Database
from app.downloader import DownloadPipeline, DownloadPipelineError
from app.errors import ErrorCode, public_error
from app.jobs import DownloadJob, JobRepository, JobStatus
from app.worker import SequentialWorker


@pytest.fixture
def repository(tmp_path: Path) -> JobRepository:
    database = Database(tmp_path / "jobs.sqlite3")
    database.initialize()
    return JobRepository(database)


class SuccessfulPipeline:
    def __init__(self, repository: JobRepository, order: list[str]) -> None:
        self.repository = repository
        self.order = order

    def process(self, job: DownloadJob) -> DownloadJob:
        self.order.append(job.id)
        self.repository.transition(job.id, JobStatus.DOWNLOADING)
        self.repository.transition(job.id, JobStatus.PROCESSING)
        return self.repository.transition(job.id, JobStatus.READY)


def test_worker_empty_queue_returns_false(repository: JobRepository) -> None:
    assert SequentialWorker(repository, SuccessfulPipeline(repository, [])).run_once() is False


def test_worker_processes_fifo_one_at_a_time(repository: JobRepository) -> None:
    jobs = [
        repository.create(f"https://example.com/{index}", media_type="video", quality="best")
        for index in range(3)
    ]
    order: list[str] = []
    worker = SequentialWorker(repository, SuccessfulPipeline(repository, order))

    assert worker.run_once() is True
    assert order == [jobs[0].id]
    assert repository.get(jobs[1].id).status is JobStatus.QUEUED  # type: ignore[union-attr]
    assert worker.run_once() is True
    assert worker.run_once() is True
    assert worker.run_once() is False
    assert order == [job.id for job in jobs]


def test_worker_failure_is_sanitized_and_next_job_continues(repository: JobRepository) -> None:
    first = repository.create("https://example.com/a", media_type="video", quality="best")
    second = repository.create("https://example.com/b", media_type="video", quality="best")
    order: list[str] = []

    class FailFirst(SuccessfulPipeline):
        def process(self, job: DownloadJob) -> DownloadJob:
            if job.id == first.id:
                raise RuntimeError("C:\\secret\\ffmpeg.exe --credential token")
            return super().process(job)

    worker = SequentialWorker(repository, FailFirst(repository, order))
    assert worker.run_once() is True
    failed = repository.get(first.id)
    assert failed is not None
    assert failed.status is JobStatus.ERROR
    assert failed.message == "Falha no processamento."
    assert failed.error == "processing_failed"
    assert "secret" not in failed.error

    assert worker.run_once() is True
    assert order == [second.id]
    assert repository.get(second.id).status is JobStatus.READY  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        ("Login required; pass cookies", ErrorCode.AUTHENTICATION_REQUIRED),
        ("Unsupported URL", ErrorCode.UNSUPPORTED_CONTENT),
        ("This content is unavailable", ErrorCode.UNAVAILABLE_CONTENT),
        ("HTTP Error 503", ErrorCode.DOWNLOAD_FAILED),
    ],
)
def test_worker_persists_category_from_wrapped_ytdlp_failure(
    repository: JobRepository,
    detail: str,
    expected: ErrorCode,
) -> None:
    job = repository.create("https://example.com/wrapped", media_type="video", quality="best")

    class WrappedFailurePipeline:
        def process(self, _job: DownloadJob) -> DownloadJob:
            try:
                raise DownloadError(detail)
            except DownloadError as exc:
                raise DownloadPipelineError("media processing failed") from exc

    worker = SequentialWorker(repository, WrappedFailurePipeline())

    assert worker.run_once() is True
    failed = repository.get(job.id)
    assert failed is not None
    assert failed.status is JobStatus.ERROR
    assert failed.error == expected.value
    assert failed.message == public_error(expected).message
    assert detail not in failed.message


def test_run_forever_waits_when_empty(repository: JobRepository) -> None:
    class StopAfterWait:
        def __init__(self) -> None:
            self.stopped = False
            self.waits: list[float | None] = []

        def is_set(self) -> bool:
            return self.stopped

        def wait(self, timeout: float | None = None) -> bool:
            self.waits.append(timeout)
            self.stopped = True
            return True

    stop = StopAfterWait()
    SequentialWorker(repository, SuccessfulPipeline(repository, [])).run_forever(stop, 0.25)
    assert stop.waits == [0.25]


def test_job_worker_fake_ytdlp_file_ready_integration(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = repository.create(
        "https://example.com/integration", media_type="audio", audio_format="mp3"
    )

    class FakeYDL:
        def __init__(self, options: dict[str, Any]) -> None:
            self.options = options

        def extract_info(self, url: str, *, download: bool) -> dict[str, str]:
            assert url == job.source_url and download is True
            self.options["progress_hooks"][0](
                {"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100}
            )
            self.options["postprocessor_hooks"][0]({"status": "started"})
            output = Path(str(self.options["outtmpl"]).replace("%(ext)s", "mp3"))
            output.write_bytes(b"audio")
            return {"id": "integration"}

    @contextmanager
    def fake_safe(options: dict[str, Any]) -> Iterator[FakeYDL]:
        yield FakeYDL(options)

    monkeypatch.setattr(downloader_module, "safe_youtube_dl", fake_safe)
    worker = SequentialWorker(repository, DownloadPipeline(repository, tmp_path))

    assert worker.run_once() is True
    completed = repository.get(job.id)
    assert completed is not None
    assert completed.status is JobStatus.READY
    assert completed.progress == 100
    assert completed.result_name == "media.mp3"
    assert completed.result_path is not None
    assert Path(completed.result_path).read_bytes() == b"audio"
