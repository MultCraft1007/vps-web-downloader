from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.api
from app.analyzer import InternalAnalysisError
from app.jobs import JobStatus
from app.main import create_app


def configure_public_app(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    analyze_limit: int = 100,
    job_limit: int = 100,
    queue_size: int = 10,
    min_free_disk_gb: float = 0,
) -> None:
    monkeypatch.setenv("VWD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("VWD_DATABASE_PATH", "jobs.sqlite3")
    monkeypatch.setenv("VWD_WORKER_ENABLED", "false")
    monkeypatch.setenv("VWD_CLEANUP_INTERVAL_SECONDS", "3600")
    monkeypatch.setenv("VWD_ANALYZE_RATE_LIMIT_PER_MINUTE", str(analyze_limit))
    monkeypatch.setenv("VWD_JOB_RATE_LIMIT_PER_MINUTE", str(job_limit))
    monkeypatch.setenv("VWD_MAX_QUEUE_SIZE", str(queue_size))
    monkeypatch.setenv("VWD_MIN_FREE_DISK_GB", str(min_free_disk_gb))


@pytest.mark.parametrize(
    ("url", "status_code", "code"),
    [
        ("", 422, "invalid_url"),
        ("example.com/watch", 422, "invalid_url"),
        ("file:///etc/passwd", 422, "invalid_url"),
        ("data:text/plain,secret", 422, "invalid_url"),
        ("http://localhost/private", 403, "blocked_destination"),
        ("http://127.0.0.1/private", 403, "blocked_destination"),
        ("http://10.0.0.1/private", 403, "blocked_destination"),
        ("http://[::1]/private", 403, "blocked_destination"),
        ("http://[fd00::1]/private", 403, "blocked_destination"),
    ],
)
def test_public_analysis_boundary_rejects_unsafe_urls_before_analyzer(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    url: str,
    status_code: int,
    code: str,
) -> None:
    configure_public_app(monkeypatch, tmp_path)

    class ForbiddenAnalyzer:
        def analyze(self, _url: str) -> None:
            raise AssertionError("unsafe URL reached yt-dlp")

    application = create_app()
    application.dependency_overrides[app.api.get_analyzer] = ForbiddenAnalyzer
    with TestClient(application) as client:
        response = client.post("/api/analyze", json={"url": url})

    assert response.status_code == status_code
    assert response.json()["detail"]["code"] == code
    assert "Traceback" not in response.text


def test_queue_limit_is_enforced_by_the_composed_application(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_public_app(monkeypatch, tmp_path, queue_size=1)
    monkeypatch.setattr(app.api, "_validate_url", lambda url: url)

    with TestClient(create_app()) as client:
        first = client.post(
            "/api/jobs",
            json={"url": "https://public.example/one", "media_type": "video", "quality": "best"},
        )
        denied = client.post(
            "/api/jobs",
            json={"url": "https://public.example/two", "media_type": "video", "quality": "best"},
        )
        jobs = client.app.state.repository.list_all()

    assert first.status_code == 201
    assert (denied.status_code, denied.json()["detail"]["code"]) == (503, "queue_full")
    assert len(jobs) == 1


def test_rate_limit_blocks_before_analysis_and_does_not_trust_unconfigured_proxy_header(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_public_app(monkeypatch, tmp_path, analyze_limit=1)
    monkeypatch.setattr(app.api, "_validate_url", lambda url: url)
    calls = 0

    class Analyzer:
        def analyze(self, _url: str) -> dict[str, object]:
            nonlocal calls
            calls += 1
            return {
                "type": "video",
                "title": "safe",
                "id": "1",
                "thumbnail": None,
                "duration": None,
                "author": None,
                "video_options": ["best"],
            }

    application = create_app()
    application.dependency_overrides[app.api.get_analyzer] = Analyzer
    with TestClient(application) as client:
        first = client.post(
            "/api/analyze",
            json={"url": "https://public.example/one"},
            headers={"CF-Connecting-IP": "198.51.100.1"},
        )
        denied = client.post(
            "/api/analyze",
            json={"url": "https://public.example/two"},
            headers={"CF-Connecting-IP": "198.51.100.2"},
        )

    assert first.status_code == 200
    assert denied.status_code == 429
    assert denied.json()["detail"]["code"] == "rate_limited"
    assert int(denied.headers["retry-after"]) >= 1
    assert calls == 1


def test_disk_floor_fails_reserved_job_without_starting_download_or_leaking_capacity(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_public_app(monkeypatch, tmp_path, min_free_disk_gb=999_999_999_999)
    monkeypatch.setattr(app.api, "_validate_url", lambda url: url)

    with TestClient(create_app()) as client:
        created = client.post(
            "/api/jobs",
            json={"url": "https://public.example/video", "media_type": "video", "quality": "best"},
        )
        assert created.status_code == 201
        assert client.app.state.worker.run_once() is True
        response = client.get(f"/api/jobs/{created.json()['job_id']}")

    body = response.json()
    assert body["status"] == JobStatus.ERROR
    assert body["error_code"] == "insufficient_disk"
    assert "999" not in response.text and str(tmp_path) not in response.text


def test_internal_analysis_error_and_external_result_are_sanitized(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_public_app(monkeypatch, tmp_path)
    monkeypatch.setattr(app.api, "_validate_url", lambda url: url)
    secret = str(tmp_path / "private-token.txt")

    class BrokenAnalyzer:
        def analyze(self, _url: str) -> None:
            raise InternalAnalysisError(f"Traceback: token at {secret}")

    application = create_app()
    application.dependency_overrides[app.api.get_analyzer] = BrokenAnalyzer
    with TestClient(application) as client:
        analyzed = client.post("/api/analyze", json={"url": "https://public.example/video"})

        repository = client.app.state.repository
        job = repository.create("https://public.example/video", media_type="video", quality="best")
        for target in (JobStatus.PREPARING, JobStatus.DOWNLOADING, JobStatus.PROCESSING):
            repository.transition(job.id, target)
        outside = tmp_path / "outside-secret.mp4"
        outside.write_bytes(b"secret")
        repository.update(job.id, result_path=str(outside), result_name="..\\evil\r\n.mp4")
        repository.transition(job.id, JobStatus.READY)
        delivered = client.get(f"/api/jobs/{job.id}/download?path={secret}")

    assert analyzed.status_code == 500
    assert analyzed.json()["detail"]["code"] == "analysis_error"
    assert secret not in analyzed.text and "Traceback" not in analyzed.text
    assert delivered.status_code == 404
    assert secret not in delivered.text and str(outside) not in delivered.text
