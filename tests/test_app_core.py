from __future__ import annotations

from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient

import app.api
import app.main
from app.config import Settings
from app.downloader import DownloadPipeline
from app.jobs import JobRepository
from app.main import create_app
from app.worker import SequentialWorker


def configure_app(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    worker_enabled: str = "false",
) -> None:
    monkeypatch.setenv("VWD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("VWD_DATABASE_PATH", "state.sqlite3")
    monkeypatch.setenv("VWD_WORKER_ENABLED", worker_enabled)


def test_settings_use_configurable_runtime_values(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VWD_DATA_DIR", str(tmp_path / "custom"))
    monkeypatch.setenv("VWD_DATABASE_PATH", "state.sqlite3")
    monkeypatch.setenv("VWD_WORKER_ENABLED", "off")
    monkeypatch.setenv("VWD_WORKER_POLL_INTERVAL", "0.25")
    monkeypatch.setenv("VWD_FFMPEG_LOCATION", str(tmp_path / "ffmpeg"))

    settings = Settings.from_env()

    assert settings.data_dir == (tmp_path / "custom").resolve()
    assert settings.database_path == (tmp_path / "custom" / "state.sqlite3").resolve()
    assert settings.worker_enabled is False
    assert settings.worker_poll_interval == 0.25
    assert settings.ffmpeg_location == (tmp_path / "ffmpeg").resolve()


def test_settings_worker_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VWD_WORKER_ENABLED", raising=False)
    monkeypatch.delenv("VWD_WORKER_POLL_INTERVAL", raising=False)
    monkeypatch.delenv("VWD_FFMPEG_LOCATION", raising=False)

    settings = Settings.from_env()

    assert settings.worker_enabled is True
    assert settings.worker_poll_interval == 1.0
    assert settings.ffmpeg_location is None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("VWD_WORKER_ENABLED", "sometimes"),
        ("VWD_WORKER_POLL_INTERVAL", "zero"),
        ("VWD_WORKER_POLL_INTERVAL", "0"),
        ("VWD_WORKER_POLL_INTERVAL", "-1"),
        ("VWD_WORKER_POLL_INTERVAL", "nan"),
        ("VWD_WORKER_POLL_INTERVAL", "inf"),
    ],
)
def test_invalid_worker_configuration_fails_fast(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        Settings.from_env()


def test_application_starts_and_health_check_succeeds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_app(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_home_page_can_be_opened(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    configure_app(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert "VPS Web Downloader" in response.text


def test_lifespan_exposes_services_without_starting_disabled_worker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_app(monkeypatch, tmp_path)
    application = create_app()

    with TestClient(application):
        assert isinstance(application.state.repository, JobRepository)
        assert isinstance(application.state.pipeline, DownloadPipeline)
        assert isinstance(application.state.worker, SequentialWorker)
        assert application.state.worker_thread is None
        assert application.state.worker_stop_event.is_set() is False

    assert application.state.worker_stop_event.is_set() is True


def test_enabled_worker_starts_once_and_stops_cleanly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_app(monkeypatch, tmp_path, worker_enabled="true")
    monkeypatch.setenv("VWD_WORKER_POLL_INTERVAL", "0.125")
    calls: list[tuple[Event, float]] = []

    class FakeWorker:
        def __init__(self, repository: JobRepository, pipeline: DownloadPipeline) -> None:
            self.repository = repository
            self.pipeline = pipeline

        def run_forever(self, stop_event: Event, poll_interval: float) -> None:
            calls.append((stop_event, poll_interval))
            stop_event.wait()

    monkeypatch.setattr(app.main, "SequentialWorker", FakeWorker)
    application = create_app()

    with TestClient(application):
        worker_thread = application.state.worker_thread
        assert worker_thread is not None
        assert worker_thread.name == "vwd-sequential-worker"
        assert worker_thread.daemon is False
        assert worker_thread.is_alive() is True

    assert len(calls) == 1
    assert calls[0][1] == 0.125
    assert calls[0][0].is_set() is True
    assert worker_thread.is_alive() is False


def test_create_and_read_queued_job_smoke(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    configure_app(monkeypatch, tmp_path)
    monkeypatch.setattr(app.api, "_validate_url", lambda url: url)

    with TestClient(create_app()) as client:
        created = client.post(
            "/api/jobs",
            json={
                "url": "https://media.example/video",
                "media_type": "video",
                "quality": "720",
            },
        )
        assert created.status_code == 201

        status_response = client.get(f"/api/jobs/{created.json()['job_id']}")

    assert status_response.status_code == 200
    assert status_response.json() == {
        "job_id": created.json()["job_id"],
        "status": "queued",
        "progress": 0.0,
        "message": None,
        "download_available": False,
    }
