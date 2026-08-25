from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.api as api_module
from app.api import get_repository, router
from app.database import Database
from app.jobs import DownloadJob, JobRepository, JobStatus
from app.security import BlockedDestinationError


@pytest.fixture
def repository(tmp_path: Path) -> JobRepository:
    database = Database(tmp_path / "jobs.sqlite3")
    database.initialize()
    return JobRepository(database)


@pytest.fixture
def client(repository: JobRepository, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    application = FastAPI()
    application.include_router(router)
    application.dependency_overrides[get_repository] = lambda: repository
    monkeypatch.setattr(api_module, "validate_public_url", lambda url: url)
    return TestClient(application)


def _queued_count(repository: JobRepository) -> int:
    return len(repository.list_by_status(JobStatus.QUEUED))


@pytest.mark.parametrize("quality", ["best", "1080", "720", "480", "360"])
def test_create_video_job(client: TestClient, repository: JobRepository, quality: str) -> None:
    response = client.post(
        "/api/jobs",
        json={"url": "https://public.example/video", "media_type": "video", "quality": quality},
    )

    assert response.status_code == 201
    assert response.json()["status"] == "queued"
    job = repository.get(response.json()["job_id"])
    assert job is not None
    assert (job.source_url, job.media_type, job.quality, job.audio_format, job.status) == (
        "https://public.example/video",
        "video",
        quality,
        None,
        JobStatus.QUEUED,
    )


@pytest.mark.parametrize("audio_format", ["mp3", "m4a", "opus", "best"])
def test_create_audio_job(client: TestClient, repository: JobRepository, audio_format: str) -> None:
    response = client.post(
        "/api/jobs",
        json={
            "url": "https://public.example/audio",
            "media_type": "audio",
            "audio_format": audio_format,
        },
    )

    assert response.status_code == 201
    job = repository.get(response.json()["job_id"])
    assert job is not None
    assert (job.media_type, job.quality, job.audio_format) == ("audio", None, audio_format)


@pytest.mark.parametrize(
    "payload",
    [
        {"url": "https://public.example/x", "media_type": "document", "quality": "best"},
        {"url": "https://public.example/x", "media_type": "video", "quality": "4k"},
        {"url": "https://public.example/x", "media_type": "audio", "audio_format": "wav"},
        {"url": "https://public.example/x", "media_type": "video"},
        {
            "url": "https://public.example/x",
            "media_type": "video",
            "quality": "best",
            "audio_format": "mp3",
        },
        {"url": "https://public.example/x", "media_type": "audio"},
        {
            "url": "https://public.example/x",
            "media_type": "audio",
            "audio_format": "best",
            "quality": "720",
        },
        {
            "url": "https://public.example/x",
            "media_type": "video",
            "quality": "best",
            "format_selector": "bestvideo+ba",
        },
    ],
)
def test_invalid_job_payload_never_creates_record(
    client: TestClient, repository: JobRepository, payload: dict[str, str]
) -> None:
    response = client.post("/api/jobs", json=payload)

    assert response.status_code == 422
    assert _queued_count(repository) == 0


def test_url_is_revalidated_before_create(
    client: TestClient,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    validator = Mock(side_effect=BlockedDestinationError("secret internal IP"))
    monkeypatch.setattr(api_module, "validate_public_url", validator)

    response = client.post(
        "/api/jobs",
        json={"url": "http://localhost/video", "media_type": "video", "quality": "best"},
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "blocked_destination"
    assert "secret internal IP" not in response.text
    assert _queued_count(repository) == 0
    validator.assert_called_once_with("http://localhost/video")


def _job_in_status(
    repository: JobRepository,
    status: JobStatus,
    *,
    result_path: str | None = None,
    message: str | None = None,
    error: str | None = None,
    progress: float | None = 0,
) -> DownloadJob:
    job = repository.create("https://public.example/media", media_type="video", quality="best")
    if status is JobStatus.QUEUED:
        return repository.update(
            job.id, result_path=result_path, message=message, error=error, progress=progress
        )
    if status is JobStatus.ERROR:
        job = repository.transition(job.id, JobStatus.ERROR, error=error)
        return repository.update(
            job.id, result_path=result_path, message=message, progress=progress
        )
    for target in (
        JobStatus.PREPARING,
        JobStatus.DOWNLOADING,
        JobStatus.PROCESSING,
        JobStatus.READY,
    ):
        job = repository.transition(job.id, target)
        if target is status:
            break
    return repository.update(job.id, result_path=result_path, message=message, progress=progress)


@pytest.mark.parametrize(
    ("job_status", "progress", "message"),
    [
        (JobStatus.QUEUED, 0.0, None),
        (JobStatus.PREPARING, None, "Preparando"),
        (JobStatus.DOWNLOADING, 47.2, "Baixando"),
        (JobStatus.PROCESSING, None, "Processando"),
    ],
)
def test_status_endpoint_reports_active_states(
    client: TestClient,
    repository: JobRepository,
    job_status: JobStatus,
    progress: float | None,
    message: str | None,
) -> None:
    job = _job_in_status(repository, job_status, progress=progress, message=message)

    response = client.get(f"/api/jobs/{job.id}")

    assert response.status_code == 200
    assert response.json() == {
        "job_id": job.id,
        "status": job_status.value,
        "progress": progress,
        "message": message,
        "download_available": False,
    }


def test_ready_download_is_available_only_when_result_is_a_file(
    client: TestClient, repository: JobRepository, tmp_path: Path
) -> None:
    output = tmp_path / "private" / "result.mp4"
    output.parent.mkdir()
    output.write_bytes(b"media")
    ready = _job_in_status(
        repository, JobStatus.READY, result_path=str(output), progress=100, message="Pronto"
    )
    missing = _job_in_status(
        repository,
        JobStatus.READY,
        result_path=str(tmp_path / "private" / "missing.mp4"),
        progress=100,
        message="Pronto",
    )

    available = client.get(f"/api/jobs/{ready.id}")
    unavailable = client.get(f"/api/jobs/{missing.id}")

    assert available.json()["download_available"] is True
    assert unavailable.json()["download_available"] is False
    assert str(tmp_path) not in available.text
    assert "result_path" not in available.text
    assert "result_name" not in available.text


def test_error_status_is_sanitized(
    client: TestClient, repository: JobRepository, tmp_path: Path
) -> None:
    secret = f"ffmpeg failed at {tmp_path / 'private-input.webm'}"
    job = _job_in_status(
        repository,
        JobStatus.ERROR,
        message="technical subprocess output",
        error=secret,
        progress=None,
    )

    response = client.get(f"/api/jobs/{job.id}")

    assert response.status_code == 200
    assert response.json() == {
        "job_id": job.id,
        "status": "error",
        "progress": None,
        "message": "Falha no processamento.",
        "download_available": False,
    }
    assert secret not in response.text
    assert "technical subprocess output" not in response.text
    assert "error" not in response.json()


def test_missing_job_returns_sanitized_not_found(client: TestClient) -> None:
    response = client.get("/api/jobs/not-a-real-id")

    assert response.status_code == 404
    assert response.json() == {
        "detail": {"code": "job_not_found", "message": "Job não encontrado."}
    }
