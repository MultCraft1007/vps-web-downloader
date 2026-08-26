from __future__ import annotations

from pathlib import Path
from threading import Event
from time import monotonic

import pytest
from fastapi.testclient import TestClient

import app.api
import app.main
import app.sites
from app.capacity import DiskSpaceGuard
from app.cleanup import CleanupService
from app.config import Settings
from app.downloader import DownloadPipeline
from app.jobs import JobRepository, JobStatus
from app.main import _run_cleanup_forever, create_app
from app.rate_limit import InMemoryRateLimiter
from app.storage import JobStorage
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
    monkeypatch.setenv("VWD_CLEANUP_INTERVAL_SECONDS", "3600")


def test_settings_use_configurable_runtime_values(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VWD_DATA_DIR", str(tmp_path / "custom"))
    monkeypatch.setenv("VWD_DATABASE_PATH", "state.sqlite3")
    monkeypatch.setenv("VWD_WORKER_ENABLED", "off")
    monkeypatch.setenv("VWD_WORKER_POLL_INTERVAL", "0.25")
    monkeypatch.setenv("VWD_FFMPEG_LOCATION", str(tmp_path / "ffmpeg"))
    monkeypatch.setenv("VWD_JOB_TTL_MINUTES", "15")
    monkeypatch.setenv("VWD_CLEANUP_INTERVAL_SECONDS", "2.5")

    settings = Settings.from_env()

    assert settings.data_dir == (tmp_path / "custom").resolve()
    assert settings.database_path == (tmp_path / "custom" / "state.sqlite3").resolve()
    assert settings.worker_enabled is False
    assert settings.worker_poll_interval == 0.25
    assert settings.ffmpeg_location == (tmp_path / "ffmpeg").resolve()
    assert settings.job_ttl_minutes == 15
    assert settings.cleanup_interval == 2.5


def test_settings_worker_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VWD_WORKER_ENABLED", raising=False)
    monkeypatch.delenv("VWD_WORKER_POLL_INTERVAL", raising=False)
    monkeypatch.delenv("VWD_FFMPEG_LOCATION", raising=False)
    monkeypatch.delenv("VWD_JOB_TTL_MINUTES", raising=False)
    monkeypatch.delenv("VWD_CLEANUP_INTERVAL_SECONDS", raising=False)

    settings = Settings.from_env()

    assert settings.worker_enabled is True
    assert settings.worker_poll_interval == 1.0
    assert settings.ffmpeg_location is None
    assert settings.job_ttl_minutes == 60.0
    assert settings.cleanup_interval == 60.0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("VWD_WORKER_ENABLED", "sometimes"),
        ("VWD_WORKER_POLL_INTERVAL", "zero"),
        ("VWD_WORKER_POLL_INTERVAL", "0"),
        ("VWD_WORKER_POLL_INTERVAL", "-1"),
        ("VWD_WORKER_POLL_INTERVAL", "nan"),
        ("VWD_WORKER_POLL_INTERVAL", "inf"),
        ("VWD_JOB_TTL_MINUTES", "0"),
        ("VWD_CLEANUP_INTERVAL_SECONDS", "nan"),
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


def test_static_assets_are_served(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    configure_app(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        script = client.get("/static/app.js")
        stylesheet = client.get("/static/styles.css")

    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert stylesheet.status_code == 200
    assert "text/css" in stylesheet.headers["content-type"]


def test_composed_application_exposes_supported_sites_route(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_app(monkeypatch, tmp_path)
    monkeypatch.setattr(
        app.sites,
        "supported_sites_catalog",
        lambda: app.sites.SupportedSitesResponse(
            yt_dlp_version="test",
            warning="Support varies.",
            sites=[],
        ),
    )

    with TestClient(create_app()) as client:
        response = client.get("/api/sites")

    assert response.status_code == 200
    assert response.json()["yt_dlp_version"] == "test"


def test_lifespan_exposes_services_without_starting_disabled_worker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_app(monkeypatch, tmp_path)
    application = create_app()

    with TestClient(application):
        assert isinstance(application.state.repository, JobRepository)
        assert isinstance(application.state.pipeline, DownloadPipeline)
        assert isinstance(application.state.worker, SequentialWorker)
        assert isinstance(application.state.disk_guard, DiskSpaceGuard)
        assert application.state.worker.disk_guard is application.state.disk_guard
        assert isinstance(application.state.rate_limiter, InMemoryRateLimiter)
        assert isinstance(application.state.storage, JobStorage)
        assert isinstance(application.state.cleanup, CleanupService)
        assert application.state.worker_thread is None
        assert application.state.cleanup_thread.is_alive() is True
        assert application.state.worker_stop_event.is_set() is False
        assert application.state.cleanup_stop_event.is_set() is False

    assert application.state.worker_stop_event.is_set() is True
    assert application.state.cleanup_stop_event.is_set() is True
    assert application.state.cleanup_thread.is_alive() is False


def test_enabled_worker_starts_once_and_stops_cleanly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_app(monkeypatch, tmp_path, worker_enabled="true")
    monkeypatch.setenv("VWD_WORKER_POLL_INTERVAL", "0.125")
    calls: list[tuple[Event, float]] = []

    class FakeWorker:
        def __init__(
            self,
            repository: JobRepository,
            pipeline: DownloadPipeline,
            *,
            disk_guard: DiskSpaceGuard,
        ) -> None:
            self.repository = repository
            self.pipeline = pipeline
            self.disk_guard = disk_guard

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


def test_startup_recovers_interrupted_job_before_media_worker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_app(monkeypatch, tmp_path, worker_enabled="false")
    data_dir = tmp_path / "data"
    database = app.main.Database(data_dir / "state.sqlite3")
    database.initialize()
    repository = JobRepository(database)
    storage = JobStorage(data_dir)
    job = repository.create("https://media.example/video", media_type="video", quality="720")
    repository.transition(job.id, JobStatus.PREPARING)
    repository.transition(job.id, JobStatus.DOWNLOADING)
    partial = storage.create(job.id) / "media.part"
    partial.write_bytes(b"partial")

    application = create_app()
    with TestClient(application):
        recovered = application.state.repository.get(job.id)
        assert recovered is not None
        assert recovered.status is JobStatus.QUEUED
        assert not partial.exists()
        assert job.id in application.state.recovery_report.requeued_jobs


def test_startup_preserves_valid_ready_and_cleans_expired_ready(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_app(monkeypatch, tmp_path)
    data_dir = tmp_path / "data"
    database = app.main.Database(data_dir / "state.sqlite3")
    database.initialize()
    repository = JobRepository(database)
    storage = JobStorage(data_dir)

    valid = repository.create("https://media.example/valid", media_type="video", quality="best")
    repository.transition(valid.id, JobStatus.PREPARING)
    repository.transition(valid.id, JobStatus.DOWNLOADING)
    repository.transition(valid.id, JobStatus.PROCESSING)
    valid_file = storage.create(valid.id) / "valid.mp4"
    valid_file.write_bytes(b"valid")
    repository.update(valid.id, result_path=str(valid_file), result_name="valid.mp4")
    repository.transition(valid.id, JobStatus.READY)

    expired = repository.create(
        "https://media.example/expired", media_type="audio", audio_format="mp3"
    )
    repository.transition(expired.id, JobStatus.PREPARING)
    repository.transition(expired.id, JobStatus.DOWNLOADING)
    repository.transition(expired.id, JobStatus.PROCESSING)
    expired_file = storage.create(expired.id) / "expired.mp3"
    expired_file.write_bytes(b"expired")
    repository.update(expired.id, result_path=str(expired_file), result_name="expired.mp3")
    repository.transition(expired.id, JobStatus.READY)
    with database.connect() as connection:
        connection.execute(
            "UPDATE download_jobs SET expires_at = ? WHERE id = ?",
            ("2000-01-01T00:00:00+00:00", expired.id),
        )

    application = create_app()
    with TestClient(application):
        current_valid = application.state.repository.get(valid.id)
        current_expired = application.state.repository.get(expired.id)
        assert current_valid is not None and current_valid.status is JobStatus.READY
        assert valid_file.exists()
        assert current_expired is not None and current_expired.status is JobStatus.EXPIRED
        assert not expired_file.exists()


def test_periodic_cleanup_survives_failure_and_stops_cleanly() -> None:
    stop_event = Event()
    calls = 0

    class FlakyCleanup:
        def run_once(self) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("transient")
            stop_event.set()

    thread = app.main.Thread(
        target=_run_cleanup_forever,
        args=(FlakyCleanup(), stop_event, 0.001),  # type: ignore[arg-type]
        daemon=False,
    )
    started = monotonic()
    thread.start()
    thread.join(timeout=1)

    assert monotonic() - started < 1
    assert calls == 2
    assert thread.is_alive() is False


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
