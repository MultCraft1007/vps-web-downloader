from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import get_repository, get_storage, router
from app.database import Database
from app.jobs import JobRepository, JobStatus, utc_now
from app.storage import JobStorage


@pytest.fixture
def services(tmp_path: Path) -> tuple[JobRepository, JobStorage]:
    database = Database(tmp_path / "jobs.sqlite3")
    database.initialize()
    return JobRepository(database), JobStorage(tmp_path)


@pytest.fixture
def client(services: tuple[JobRepository, JobStorage]) -> TestClient:
    repository, storage = services
    application = FastAPI()
    application.include_router(router)
    application.dependency_overrides[get_repository] = lambda: repository
    application.dependency_overrides[get_storage] = lambda: storage
    return TestClient(application)


def ready_result(repository: JobRepository, storage: JobStorage, *, name: str = "video.mp4") -> str:
    job = repository.create("https://public.example/video", media_type="video", quality="best")
    for target in (
        JobStatus.PREPARING,
        JobStatus.DOWNLOADING,
        JobStatus.PROCESSING,
        JobStatus.READY,
    ):
        job = repository.transition(job.id, target)
    result = storage.create(job.id) / "media.mp4"
    result.write_bytes(b"media-result")
    repository.update(job.id, result_path=str(result), result_name=name, progress=100)
    return job.id


def test_ready_result_downloads_with_safe_content_disposition(
    client: TestClient, services: tuple[JobRepository, JobStorage]
) -> None:
    repository, storage = services
    job_id = ready_result(repository, storage, name="../vídeo\r\n.mp4")

    response = client.get(f"/api/jobs/{job_id}/download?path=C:/private/secret.txt")

    assert response.status_code == 200
    assert response.content == b"media-result"
    disposition = response.headers["content-disposition"]
    assert ".." not in disposition and "%0D" not in disposition.upper()
    assert "filename" in disposition


def test_download_rejects_missing_not_ready_expired_and_missing_result(
    client: TestClient, services: tuple[JobRepository, JobStorage]
) -> None:
    repository, storage = services
    queued = repository.create("https://public.example/queued", media_type="video", quality="best")
    expired_id = ready_result(repository, storage)
    repository.update(expired_id, expires_at=utc_now() - timedelta(seconds=1))
    missing_id = ready_result(repository, storage)
    missing_job = repository.get(missing_id)
    assert missing_job is not None and missing_job.result_path is not None
    Path(missing_job.result_path).unlink()

    missing = client.get("/api/jobs/00000000-0000-0000-0000-000000000000/download")
    not_ready = client.get(f"/api/jobs/{queued.id}/download")
    expired = client.get(f"/api/jobs/{expired_id}/download")
    absent_file = client.get(f"/api/jobs/{missing_id}/download")

    assert (missing.status_code, missing.json()["detail"]["code"]) == (404, "job_not_found")
    assert (not_ready.status_code, not_ready.json()["detail"]["code"]) == (
        409,
        "job_not_ready",
    )
    assert (expired.status_code, expired.json()["detail"]["code"]) == (410, "job_expired")
    assert (absent_file.status_code, absent_file.json()["detail"]["code"]) == (
        404,
        "result_not_found",
    )


def test_expired_or_external_result_is_never_available_or_leaked(
    client: TestClient, services: tuple[JobRepository, JobStorage], tmp_path: Path
) -> None:
    repository, storage = services
    expired_id = ready_result(repository, storage)
    repository.update(expired_id, expires_at=utc_now() - timedelta(seconds=1))
    external_id = ready_result(repository, storage)
    secret = tmp_path.parent / "outside-secret.mp4"
    secret.write_bytes(b"secret")
    repository.update(external_id, result_path=str(secret))

    expired = client.get(f"/api/jobs/{expired_id}")
    external = client.get(f"/api/jobs/{external_id}")
    external_download = client.get(f"/api/jobs/{external_id}/download")

    assert expired.json()["download_available"] is False
    assert "expires_at" in expired.json()
    assert external.json()["download_available"] is False
    assert external_download.status_code == 404
    assert str(secret) not in external.text + external_download.text
    secret.unlink()
