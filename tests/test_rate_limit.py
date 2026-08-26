from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.api as api_module
from app.api import get_analyzer, get_repository, router
from app.config import Settings
from app.database import Database
from app.jobs import JobRepository
from app.rate_limit import InMemoryRateLimiter, client_identifier
from app.storage import JobStorage


def _settings(tmp_path: Path, **changes: object) -> Settings:
    values: dict[str, object] = {
        "data_dir": tmp_path,
        "database_path": tmp_path / "jobs.sqlite3",
        "worker_enabled": False,
    }
    values.update(changes)
    return Settings(**values)  # type: ignore[arg-type]


def test_sliding_window_is_deterministic_without_sleep() -> None:
    now = [100.0]
    limiter = InMemoryRateLimiter(clock=lambda: now[0])

    assert limiter.check("analyze", "client", limit=2).allowed is True
    assert limiter.check("analyze", "client", limit=2).allowed is True
    denied = limiter.check("analyze", "client", limit=2)
    assert denied.allowed is False and denied.retry_after == 60
    now[0] += 60
    assert limiter.check("analyze", "client", limit=2).allowed is True


def test_forwarded_client_ip_requires_explicit_trusted_peer() -> None:
    from starlette.requests import Request

    untrusted = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(b"cf-connecting-ip", b"203.0.113.8")],
            "client": ("198.51.100.4", 1234),
        }
    )
    trusted = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(b"cf-connecting-ip", b"203.0.113.8")],
            "client": ("127.0.0.1", 1234),
        }
    )

    assert (
        client_identifier(untrusted, trust_proxy_headers=True, trusted_proxy_hosts=("127.0.0.1",))
        == "198.51.100.4"
    )
    assert (
        client_identifier(trusted, trust_proxy_headers=True, trusted_proxy_hosts=("127.0.0.1",))
        == "203.0.113.8"
    )


@pytest.fixture
def api_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[TestClient, Mock, JobRepository]:
    database = Database(tmp_path / "jobs.sqlite3")
    database.initialize()
    repository = JobRepository(database)
    analyzer = Mock()
    analyzer.analyze.return_value = {"type": "video", "title": "ok"}
    application = FastAPI()
    application.include_router(router)
    application.state.settings = _settings(
        tmp_path,
        analyze_rate_limit_per_minute=1,
        job_rate_limit_per_minute=1,
        max_queue_size=10,
    )
    application.state.storage = JobStorage(tmp_path)
    application.dependency_overrides[get_repository] = lambda: repository
    application.dependency_overrides[get_analyzer] = lambda: analyzer
    monkeypatch.setattr(api_module, "validate_public_url", lambda url: url)
    return TestClient(application), analyzer, repository


def test_analyze_rate_limit_prevents_analyzer_execution(
    api_client: tuple[TestClient, Mock, JobRepository],
) -> None:
    client, analyzer, _ = api_client

    assert client.post("/api/analyze", json={"url": "https://example.com/a"}).status_code == 200
    denied = client.post("/api/analyze", json={"url": "https://example.com/b"})

    assert denied.status_code == 429
    assert denied.json()["detail"]["code"] == "rate_limited"
    assert int(denied.headers["retry-after"]) > 0
    assert analyzer.analyze.call_count == 1


def test_job_rate_limit_prevents_second_record(
    api_client: tuple[TestClient, Mock, JobRepository],
) -> None:
    client, _, repository = api_client
    payload = {"url": "https://example.com/a", "media_type": "video", "quality": "best"}

    assert client.post("/api/jobs", json=payload).status_code == 201
    denied = client.post("/api/jobs", json=payload)

    assert denied.status_code == 429
    assert len(repository.list_all()) == 1


def test_rate_and_proxy_settings_are_environment_configurable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VWD_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("VWD_ANALYZE_RATE_LIMIT_PER_MINUTE", "21")
    monkeypatch.setenv("VWD_JOB_RATE_LIMIT_PER_MINUTE", "9")
    monkeypatch.setenv("VWD_TRUST_PROXY_HEADERS", "true")
    monkeypatch.setenv("VWD_TRUSTED_PROXY_HOSTS", "127.0.0.1, ::1")

    settings = Settings.from_env()

    assert settings.analyze_rate_limit_per_minute == 21
    assert settings.job_rate_limit_per_minute == 9
    assert settings.trust_proxy_headers is True
    assert settings.trusted_proxy_hosts == ("127.0.0.1", "::1")
