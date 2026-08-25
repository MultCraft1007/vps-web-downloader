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
