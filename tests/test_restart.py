from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.cleanup import recover_after_restart
from app.config import Settings
from app.database import Database
from app.jobs import DownloadJob, JobRepository, JobStatus
from app.storage import JobStorage


def make_repository(tmp_path: Path) -> JobRepository:
    database = Database(tmp_path / "data" / "jobs.sqlite3")
    database.initialize()
    return JobRepository(database, ready_ttl=timedelta(minutes=60))


def advance(repository: JobRepository, job: DownloadJob, status: JobStatus) -> DownloadJob:
    for target in (
        JobStatus.PREPARING,
        JobStatus.DOWNLOADING,
        JobStatus.PROCESSING,
        JobStatus.READY,
    ):
        job = repository.transition(job.id, target)
        if target is status:
            return job
    raise AssertionError(f"unsupported target {status}")


def test_ready_transition_sets_expiry_from_finished_time(tmp_path: Path) -> None:
    repository = make_repository(tmp_path)
    job = repository.create("https://example.com/video")

    ready = advance(repository, job, JobStatus.READY)

    assert ready.finished_at is not None
    assert ready.expires_at == ready.finished_at + timedelta(minutes=60)


def test_playlist_summary_fields_persist_across_restart(tmp_path: Path) -> None:
    repository = make_repository(tmp_path)
    job = repository.create("https://example.com/list", is_playlist=True)
    repository.update(
        job.id,
        playlist_total=5,
        playlist_completed=3,
        playlist_failed=1,
        playlist_failure_summary="1 item indisponível",
    )

    restarted = JobRepository(Database(repository.database.path))
    restored = restarted.get(job.id)

    assert restored is not None
    assert (
        restored.playlist_total,
        restored.playlist_completed,
        restored.playlist_failed,
        restored.playlist_failure_summary,
    ) == (5, 3, 1, "1 item indisponível")


def test_database_adds_playlist_summary_columns_to_existing_schema(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE download_jobs (
                id TEXT PRIMARY KEY, source_url TEXT NOT NULL, media_type TEXT,
                quality TEXT, audio_format TEXT, is_playlist INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL, progress REAL, message TEXT, result_path TEXT,
                result_name TEXT, error TEXT, created_at TEXT NOT NULL,
                started_at TEXT, finished_at TEXT, expires_at TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO download_jobs (
                id, source_url, is_playlist, status, progress, created_at
            ) VALUES ('legacy', 'https://example.com', 1, 'queued', 0, ?)
            """,
            (datetime.now(UTC).isoformat(),),
        )

    database = Database(path)
    database.initialize()
    restored = JobRepository(database).get("legacy")

    assert restored is not None
    assert restored.playlist_total is None
    assert restored.playlist_completed == 0
    assert restored.playlist_failed == 0


def test_playlist_counts_reject_impossible_or_negative_values(tmp_path: Path) -> None:
    repository = make_repository(tmp_path)
    job = repository.create("https://example.com/list", is_playlist=True)

    with pytest.raises(ValueError, match="non-negative"):
        repository.update(job.id, playlist_failed=-1)
    with pytest.raises(ValueError, match="cannot exceed"):
        repository.update(job.id, playlist_total=1, playlist_completed=2)


def test_restart_requeues_intermediate_jobs_and_removes_partial_directories(
    tmp_path: Path,
) -> None:
    repository = make_repository(tmp_path)
    storage = JobStorage(tmp_path / "data")
    queued = repository.create("https://example.com/queued")
    queued_file = storage.create(queued.id) / "keep.txt"
    queued_file.write_text("queued", encoding="utf-8")
    interrupted: list[DownloadJob] = []
    for status in (
        JobStatus.PREPARING,
        JobStatus.DOWNLOADING,
        JobStatus.PROCESSING,
    ):
        job = repository.create(f"https://example.com/{status.value}")
        job = advance(repository, job, status)
        directory = storage.create(job.id)
        (directory / "media.part").write_bytes(b"partial")
        repository.update(job.id, progress=42, message="Interrupted")
        interrupted.append(job)

    report = recover_after_restart(repository, storage)

    assert report.requeued_jobs == tuple(job.id for job in interrupted)
    assert report.removed_partial_directories == 3
    assert queued_file.is_file()
    for job in interrupted:
        recovered = repository.get(job.id)
        assert recovered is not None
        assert recovered.status is JobStatus.QUEUED
        assert recovered.progress == 0
        assert recovered.started_at is None
        assert storage.job_dir(job.id).exists() is False


def test_restart_keeps_valid_ready_and_reports_expired_ready_for_cleanup(
    tmp_path: Path,
) -> None:
    repository = make_repository(tmp_path)
    storage = JobStorage(tmp_path / "data")
    now = datetime(2026, 5, 1, tzinfo=UTC)

    valid = advance(
        repository,
        repository.create("https://example.com/valid"),
        JobStatus.READY,
    )
    valid_file = storage.create(valid.id) / "valid.mp4"
    valid_file.write_bytes(b"media")
    repository.update(
        valid.id,
        result_path=str(valid_file),
        expires_at=now + timedelta(minutes=30),
    )

    due = advance(
        repository,
        repository.create("https://example.com/due"),
        JobStatus.READY,
    )
    due_file = storage.create(due.id) / "due.mp4"
    due_file.write_bytes(b"media")
    repository.update(due.id, result_path=str(due_file), expires_at=now - timedelta(seconds=1))

    report = recover_after_restart(repository, storage, now=now)

    assert report.valid_ready_jobs == (valid.id, due.id)
    assert report.cleanup_eligible_jobs == (due.id,)
    assert repository.get(valid.id).status is JobStatus.READY  # type: ignore[union-attr]
    assert repository.get(due.id).status is JobStatus.READY  # type: ignore[union-attr]
    assert valid_file.is_file() and due_file.is_file()
    assert [job.id for job in repository.list_ready_for_cleanup(now)] == [due.id]


def test_ttl_and_cleanup_interval_are_configurable_with_safe_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VWD_JOB_TTL_MINUTES", raising=False)
    monkeypatch.delenv("VWD_CLEANUP_INTERVAL_SECONDS", raising=False)
    defaults = Settings.from_env()
    assert defaults.job_ttl_minutes == 60
    assert defaults.cleanup_interval == 60

    monkeypatch.setenv("VWD_JOB_TTL_MINUTES", "15")
    monkeypatch.setenv("VWD_CLEANUP_INTERVAL_SECONDS", "12.5")
    configured = Settings.from_env()
    assert configured.job_ttl_minutes == 15
    assert configured.cleanup_interval == 12.5


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("VWD_JOB_TTL_MINUTES", "0"),
        ("VWD_JOB_TTL_MINUTES", "nan"),
        ("VWD_CLEANUP_INTERVAL_SECONDS", "-1"),
    ],
)
def test_invalid_lifecycle_configuration_fails_fast(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        Settings.from_env()
