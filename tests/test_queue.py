from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.database import Database
from app.jobs import JobRepository, JobStatus


def make_repository(tmp_path: Path) -> JobRepository:
    database = Database(tmp_path / "queue.sqlite3")
    database.initialize()
    return JobRepository(database)


def test_empty_queue_returns_none(tmp_path: Path) -> None:
    assert make_repository(tmp_path).reserve_next() is None


def test_jobs_are_reserved_fifo_with_rowid_as_stable_tiebreaker(tmp_path: Path) -> None:
    repository = make_repository(tmp_path)
    jobs = [repository.create(f"https://example.com/{name}") for name in ("A", "B", "C")]
    with repository.database.connect() as connection:
        connection.execute(
            "UPDATE download_jobs SET created_at = ?",
            ("2024-01-01T00:00:00+00:00",),
        )

    reserved = [repository.reserve_next(), repository.reserve_next(), repository.reserve_next()]

    assert [job.id for job in reserved if job is not None] == [job.id for job in jobs]
    assert all(job is not None and job.status is JobStatus.PREPARING for job in reserved)
    assert all(job is not None and job.started_at is not None for job in reserved)
    assert repository.reserve_next() is None


def test_reservation_skips_non_queued_jobs(tmp_path: Path) -> None:
    repository = make_repository(tmp_path)
    first = repository.create("https://example.com/A")
    second = repository.create("https://example.com/B")
    repository.transition(first.id, JobStatus.PREPARING)

    reserved = repository.reserve_next()

    assert reserved is not None
    assert reserved.id == second.id


def test_concurrent_reservations_never_duplicate_a_job(tmp_path: Path) -> None:
    repository = make_repository(tmp_path)
    queued = [repository.create(f"https://example.com/{index}") for index in range(8)]

    with ThreadPoolExecutor(max_workers=8) as executor:
        reserved = list(executor.map(lambda _: repository.reserve_next(), queued))

    reserved_ids = [job.id for job in reserved if job is not None]
    assert len(reserved_ids) == len(queued)
    assert len(set(reserved_ids)) == len(queued)
    assert set(reserved_ids) == {job.id for job in queued}


def test_only_one_concurrent_worker_can_reserve_a_single_job(tmp_path: Path) -> None:
    repository = make_repository(tmp_path)
    queued = repository.create("https://example.com/only")

    with ThreadPoolExecutor(max_workers=8) as executor:
        reserved = list(executor.map(lambda _: repository.reserve_next(), range(8)))

    claimed = [job for job in reserved if job is not None]
    assert [job.id for job in claimed] == [queued.id]
    assert repository.get(queued.id) == claimed[0]
