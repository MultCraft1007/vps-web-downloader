from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.capacity import DiskSpaceGuard, InsufficientDiskError, QueueCapacityError
from app.config import Settings
from app.database import Database
from app.jobs import DownloadJob, JobRepository, JobStatus
from app.worker import SequentialWorker


@pytest.fixture
def repository(tmp_path: Path) -> JobRepository:
    database = Database(tmp_path / "jobs.sqlite3")
    database.initialize()
    return JobRepository(database)


def test_queue_capacity_check_and_insert_are_one_transaction(
    repository: JobRepository,
) -> None:
    first = repository.create_with_capacity(
        "https://example.com/a", max_pending=1, media_type="video", quality="best"
    )

    with pytest.raises(QueueCapacityError):
        repository.create_with_capacity(
            "https://example.com/b", max_pending=1, media_type="video", quality="best"
        )

    assert [job.id for job in repository.list_all()] == [first.id]


def test_terminal_jobs_do_not_consume_queue_capacity(repository: JobRepository) -> None:
    first = repository.create_with_capacity(
        "https://example.com/a", max_pending=1, media_type="video", quality="best"
    )
    repository.transition(first.id, JobStatus.ERROR, error="download_failed")

    second = repository.create_with_capacity(
        "https://example.com/b", max_pending=1, media_type="video", quality="best"
    )

    assert second.status is JobStatus.QUEUED


def test_disk_guard_uses_configured_floor(tmp_path: Path) -> None:
    usage = lambda _: SimpleNamespace(total=100, used=91, free=9)  # noqa: E731
    guard = DiskSpaceGuard(tmp_path, minimum_free_bytes=10, disk_usage=usage)

    with pytest.raises(InsufficientDiskError):
        guard.ensure_available()


def test_worker_rejects_low_disk_without_starting_pipeline(
    repository: JobRepository, tmp_path: Path
) -> None:
    job = repository.create("https://example.com/a", media_type="video", quality="best")

    class Pipeline:
        called = False

        def process(self, queued: DownloadJob) -> DownloadJob:
            self.called = True
            return queued

    pipeline = Pipeline()
    guard = DiskSpaceGuard(
        tmp_path,
        minimum_free_bytes=10,
        disk_usage=lambda _: SimpleNamespace(total=100, used=100, free=0),
    )

    assert SequentialWorker(repository, pipeline, disk_guard=guard).run_once() is True
    failed = repository.get(job.id)
    assert failed is not None
    assert failed.status is JobStatus.ERROR
    assert failed.error == "insufficient_disk"
    assert failed.message == (
        "Servidor sem espaço disponível suficiente para iniciar este download."
    )
    assert pipeline.called is False


def test_capacity_settings_are_environment_configurable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VWD_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("VWD_MAX_QUEUE_SIZE", "17")
    monkeypatch.setenv("VWD_MIN_FREE_DISK_GB", "2.5")

    settings = Settings.from_env()

    assert settings.max_queue_size == 17
    assert settings.min_free_disk_gb == 2.5
