from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.cleanup import CleanupService
from app.database import Database
from app.jobs import DownloadJob, JobRepository, JobStatus
from app.storage import JobStorage


def make_services(tmp_path: Path) -> tuple[JobRepository, JobStorage]:
    database = Database(tmp_path / "data" / "jobs.sqlite3")
    database.initialize()
    return JobRepository(database), JobStorage(tmp_path / "data")


def advance(repository: JobRepository, job: DownloadJob, status: JobStatus) -> DownloadJob:
    for target in (
        JobStatus.PREPARING,
        JobStatus.DOWNLOADING,
        JobStatus.PROCESSING,
        JobStatus.READY,
    ):
        if job.status is target:
            continue
        job = repository.transition(job.id, target)
        if target is status:
            return job
    return job


def test_cleanup_expires_due_ready_job_and_removes_directory_idempotently(
    tmp_path: Path,
) -> None:
    repository, storage = make_services(tmp_path)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    job = repository.create("https://example.com/video")
    job = advance(repository, job, JobStatus.READY)
    result = storage.create(job.id) / "result.mp4"
    result.write_bytes(b"media")
    repository.update(job.id, result_path=str(result), expires_at=now - timedelta(seconds=1))
    cleanup = CleanupService(repository, storage)

    first = cleanup.run_once(now=now)
    second = cleanup.run_once(now=now)

    assert first.expired_jobs == 1
    assert first.removed_directories == 1
    assert repository.get(job.id).status is JobStatus.EXPIRED  # type: ignore[union-attr]
    assert storage.job_dir(job.id).exists() is False
    assert second.expired_jobs == 0
    assert second.removed_directories == 0


def test_cleanup_preserves_all_active_job_directories(tmp_path: Path) -> None:
    repository, storage = make_services(tmp_path)
    jobs: list[DownloadJob] = []
    for target in (
        JobStatus.QUEUED,
        JobStatus.PREPARING,
        JobStatus.DOWNLOADING,
        JobStatus.PROCESSING,
    ):
        job = repository.create(f"https://example.com/{target.value}")
        if target is not JobStatus.QUEUED:
            job = advance(repository, job, target)
        directory = storage.create(job.id)
        (directory / "active.part").write_bytes(b"partial")
        jobs.append(job)

    report = CleanupService(repository, storage, orphan_grace=timedelta(0)).run_once()

    assert report.removed_directories == 0
    assert report.removed_parts == 0
    assert all((storage.job_dir(job.id) / "active.part").is_file() for job in jobs)


def test_cleanup_removes_terminal_parts_and_only_old_uuid_orphans(tmp_path: Path) -> None:
    repository, storage = make_services(tmp_path)
    now = datetime.now(UTC)
    failed = repository.create("https://example.com/error")
    repository.transition(failed.id, JobStatus.ERROR)
    (storage.create(failed.id) / "abandoned.part").write_bytes(b"partial")

    old_orphan = str(uuid4())
    old_directory = storage.create(old_orphan)
    (old_directory / "orphan.tmp").write_bytes(b"partial")
    old_timestamp = (now - timedelta(hours=2)).timestamp()
    os.utime(old_directory, (old_timestamp, old_timestamp))
    recent_orphan = str(uuid4())
    recent_directory = storage.create(recent_orphan)
    invalid_directory = storage.jobs_root / "not-a-uuid"
    invalid_directory.mkdir()

    report = CleanupService(repository, storage, orphan_grace=timedelta(hours=1)).run_once(now=now)

    assert report.removed_parts == 1
    assert report.removed_orphans == 1
    assert old_directory.exists() is False
    assert recent_directory.is_dir()
    assert invalid_directory.is_dir()


def test_cleanup_finishes_directory_removal_for_previously_expired_job(tmp_path: Path) -> None:
    repository, storage = make_services(tmp_path)
    job = repository.create("https://example.com/video")
    job = advance(repository, job, JobStatus.READY)
    repository.transition(job.id, JobStatus.EXPIRED)
    directory = storage.create(job.id)
    (directory / "stale.mp4").write_bytes(b"media")

    report = CleanupService(repository, storage).run_once()

    assert report.removed_directories == 1
    assert directory.exists() is False


def test_cleanup_failure_for_one_expired_job_does_not_block_later_jobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository, storage = make_services(tmp_path)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    jobs: list[DownloadJob] = []
    for name in ("first", "second"):
        job = advance(
            repository,
            repository.create(f"https://example.com/{name}"),
            JobStatus.READY,
        )
        directory = storage.create(job.id)
        (directory / "result.mp4").write_bytes(b"media")
        repository.update(job.id, expires_at=now - timedelta(seconds=1))
        jobs.append(job)

    real_remove = storage.remove
    remove = Mock(side_effect=OSError("busy"))

    def fail_first_only(job_id: str) -> bool:
        if job_id == jobs[0].id:
            return remove(job_id)
        return real_remove(job_id)

    monkeypatch.setattr(storage, "remove", fail_first_only)

    report = CleanupService(repository, storage).run_once(now=now)

    assert report.expired_jobs == 1
    assert report.removed_directories == 1
    assert repository.get(jobs[0].id).status is JobStatus.READY  # type: ignore[union-attr]
    assert repository.get(jobs[1].id).status is JobStatus.EXPIRED  # type: ignore[union-attr]
    assert storage.job_dir(jobs[0].id).is_dir()
    assert storage.job_dir(jobs[1].id).exists() is False
    remove.assert_called_once_with(jobs[0].id)

    monkeypatch.setattr(storage, "remove", real_remove)
    retry = CleanupService(repository, storage).run_once(now=now)
    assert retry.expired_jobs == 1
    assert retry.removed_directories == 1
    assert repository.get(jobs[0].id).status is JobStatus.EXPIRED  # type: ignore[union-attr]


def test_failed_part_unlink_does_not_block_later_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository, storage = make_services(tmp_path)
    failed = repository.create("https://example.com/error")
    repository.transition(failed.id, JobStatus.ERROR)
    directory = storage.create(failed.id)
    blocked = directory / "a.part"
    removable = directory / "b.part"
    blocked.write_bytes(b"blocked")
    removable.write_bytes(b"removable")
    real_unlink = Path.unlink

    def fail_one(path: Path, *args: object, **kwargs: object) -> None:
        if path == blocked:
            raise OSError("file is locked")
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_one)

    report = CleanupService(repository, storage).run_once()

    assert report.removed_parts == 1
    assert blocked.is_file()
    assert removable.exists() is False
