from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest

from app.database import Database
from app.jobs import InvalidJobTransition, JobRepository, JobStatus


@pytest.fixture
def repository(tmp_path: Path) -> JobRepository:
    database = Database(tmp_path / "data" / "jobs.sqlite3")
    database.initialize()
    return JobRepository(database)


def test_database_initialization_is_idempotent_and_persistent(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "jobs.sqlite3"
    first = Database(path)
    first.initialize()
    first.initialize()
    created = JobRepository(first).create("https://example.com/video")

    restarted = Database(path)
    restarted.initialize()

    assert JobRepository(restarted).get(created.id) == created


def test_database_upgrades_legacy_not_null_progress_without_data_loss(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite3"
    database = Database(path)
    with database.connect() as connection:
        connection.executescript(
            """
            CREATE TABLE download_jobs (
                id TEXT PRIMARY KEY, source_url TEXT NOT NULL, media_type TEXT, quality TEXT,
                audio_format TEXT, is_playlist INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0, message TEXT,
                result_path TEXT, result_name TEXT, error TEXT, created_at TEXT NOT NULL,
                started_at TEXT, finished_at TEXT, expires_at TEXT
            );
            CREATE INDEX idx_download_jobs_status ON download_jobs(status);
            INSERT INTO download_jobs (
                id, source_url, is_playlist, status, progress, created_at
            ) VALUES (
                'legacy-id', 'https://example.com/legacy', 0, 'queued', 25,
                '2024-01-01T00:00:00+00:00'
            );
            """
        )

    database.initialize()
    database.initialize()

    repository = JobRepository(database)
    migrated = repository.get("legacy-id")
    assert migrated is not None
    assert migrated.progress == 25
    assert repository.update("legacy-id", progress=None).progress is None
    with database.connect() as connection:
        progress_column = next(
            row
            for row in connection.execute("PRAGMA table_info(download_jobs)")
            if row[1] == "progress"
        )
    assert progress_column[3] == 0


def test_job_create_and_retrieve_uses_unpredictable_uuid(repository: JobRepository) -> None:
    first = repository.create("https://example.com/one")
    second = repository.create("https://example.com/two", is_playlist=True)

    assert UUID(first.id).version == 4
    assert first.id != second.id
    assert repository.get(first.id) == first
    assert repository.get("missing") is None


def test_job_update_and_list_by_status(repository: JobRepository) -> None:
    first = repository.create("https://example.com/one")
    repository.create("https://example.com/two")

    updated = repository.update(first.id, progress=42, message="Em andamento")
    transitioned = repository.transition(updated.id, JobStatus.PREPARING)

    assert transitioned.progress == 42
    assert transitioned.message == "Em andamento"
    assert transitioned.started_at is not None
    assert [job.id for job in repository.list_by_status(JobStatus.PREPARING)] == [first.id]


def test_normal_state_machine_flow(repository: JobRepository) -> None:
    job = repository.create("https://example.com/video")

    for status in (
        JobStatus.PREPARING,
        JobStatus.DOWNLOADING,
        JobStatus.PROCESSING,
        JobStatus.READY,
        JobStatus.EXPIRED,
    ):
        job = repository.transition(job.id, status)

    assert job.status is JobStatus.EXPIRED
    assert job.finished_at is not None


def test_invalid_state_transition_is_rejected_without_mutation(repository: JobRepository) -> None:
    job = repository.create("https://example.com/video")

    with pytest.raises(InvalidJobTransition):
        repository.transition(job.id, JobStatus.READY)

    assert repository.get(job.id) == job


def test_active_job_can_transition_to_error(repository: JobRepository) -> None:
    job = repository.create("https://example.com/video")
    failed = repository.transition(job.id, JobStatus.ERROR, error="failure")

    assert failed.status is JobStatus.ERROR
    assert failed.error == "failure"
    assert failed.finished_at is not None


@pytest.mark.parametrize("progress", [-0.1, 100.1])
def test_progress_must_be_in_range(repository: JobRepository, progress: float) -> None:
    job = repository.create("https://example.com/video")

    with pytest.raises(ValueError, match="between 0 and 100"):
        repository.update(job.id, progress=progress)


def test_progress_can_be_unknown(repository: JobRepository) -> None:
    job = repository.create("https://example.com/video")

    updated = repository.update(job.id, progress=None)

    assert updated.progress is None
    assert repository.get(job.id) == updated
