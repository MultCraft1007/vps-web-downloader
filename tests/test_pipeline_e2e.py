from __future__ import annotations

import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from yt_dlp.utils import DownloadError

import app.api
import app.downloader as downloader_module
from app.errors import ErrorCode, public_error
from app.jobs import JobStatus, utc_now
from app.main import create_app


def configure_app(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, ttl_minutes: float = 60
) -> None:
    monkeypatch.setenv("VWD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("VWD_DATABASE_PATH", "jobs.sqlite3")
    monkeypatch.setenv("VWD_WORKER_ENABLED", "false")
    monkeypatch.setenv("VWD_CLEANUP_INTERVAL_SECONDS", "3600")
    monkeypatch.setenv("VWD_MIN_FREE_DISK_GB", "0")
    monkeypatch.setenv("VWD_ANALYZE_RATE_LIMIT_PER_MINUTE", "100")
    monkeypatch.setenv("VWD_JOB_RATE_LIMIT_PER_MINUTE", "100")
    monkeypatch.setenv("VWD_JOB_TTL_MINUTES", str(ttl_minutes))
    monkeypatch.setattr(app.api, "_validate_url", lambda url: url)
    monkeypatch.setattr(downloader_module, "validate_public_url", lambda url: url)


def install_media_fake(
    monkeypatch: pytest.MonkeyPatch,
    *,
    playlist_entries: list[object] | None = None,
) -> list[dict[str, Any]]:
    captured: list[dict[str, Any]] = []

    class FakeYDL:
        def __init__(self, options: dict[str, Any]) -> None:
            self.options = options

        def extract_info(self, url: str, *, download: bool) -> dict[str, object]:
            if not download:
                return {"title": "Integration Playlist", "entries": iter(playlist_entries or [])}
            if url.endswith("/fail"):
                raise DownloadError("private extractor stack and token")
            self.options["progress_hooks"][0](
                {"status": "downloading", "downloaded_bytes": 3, "total_bytes": 4}
            )
            self.options["postprocessor_hooks"][0]({"status": "started"})
            extension = "mp4"
            postprocessors = self.options.get("postprocessors", [])
            if postprocessors:
                extension = str(postprocessors[0]["preferredcodec"])
            output = Path(str(self.options["outtmpl"]).replace("%(ext)s", extension))
            output.write_bytes(f"fake:{url}".encode())
            return {"id": url.rsplit("/", 1)[-1]}

    @contextmanager
    def fake_safe(options: dict[str, Any]) -> Iterator[FakeYDL]:
        captured.append(options)
        yield FakeYDL(options)

    monkeypatch.setattr(downloader_module, "safe_youtube_dl", fake_safe)
    return captured


@pytest.mark.parametrize(
    ("technical_detail", "expected_code"),
    [
        ("Sign in with cookies token=private", ErrorCode.AUTHENTICATION_REQUIRED),
        ("Unsupported URL: https://private.example/item", ErrorCode.UNSUPPORTED_CONTENT),
        ("Video unavailable at C:/private/source", ErrorCode.UNAVAILABLE_CONTENT),
        ("TLS transfer failed with secret bearer token", ErrorCode.DOWNLOAD_FAILED),
        ("ffmpeg merge failed at C:/private/input.webm", ErrorCode.PROCESSING_FAILED),
    ],
)
def test_real_pipeline_worker_and_status_classify_nested_ytdlp_failures_safely(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    technical_detail: str,
    expected_code: ErrorCode,
) -> None:
    configure_app(monkeypatch, tmp_path)

    class FailingYDL:
        def extract_info(self, _url: str, *, download: bool) -> None:
            assert download is True
            raise DownloadError(technical_detail)

    @contextmanager
    def failing_safe(_options: dict[str, Any]) -> Iterator[FailingYDL]:
        yield FailingYDL()

    monkeypatch.setattr(downloader_module, "safe_youtube_dl", failing_safe)

    with TestClient(create_app()) as client:
        created = client.post(
            "/api/jobs",
            json={
                "url": "https://public.example/failing-media",
                "media_type": "video",
                "quality": "best",
            },
        )
        assert created.status_code == 201
        job_id = created.json()["job_id"]

        assert client.app.state.worker.run_once() is True
        persisted = client.app.state.repository.get(job_id)
        response = client.get(f"/api/jobs/{job_id}")

    expected = public_error(expected_code)
    assert persisted is not None
    assert persisted.status is JobStatus.ERROR
    assert persisted.error == expected.code.value
    assert persisted.message == expected.message
    assert response.status_code == 200
    assert response.json()["status"] == "error"
    assert response.json()["error_code"] == expected.code.value
    assert response.json()["message"] == expected.message
    assert technical_detail not in response.text
    assert "Traceback" not in response.text


@pytest.mark.parametrize(
    ("payload", "extension"),
    [
        ({"media_type": "video", "quality": "720"}, ".mp4"),
        ({"media_type": "audio", "audio_format": "mp3"}, ".mp3"),
    ],
)
def test_api_queue_worker_fake_ytdlp_ready_and_browser_delivery(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    payload: dict[str, str],
    extension: str,
) -> None:
    configure_app(monkeypatch, tmp_path)
    captured = install_media_fake(monkeypatch)

    with TestClient(create_app()) as client:
        created = client.post("/api/jobs", json={"url": "https://public.example/media", **payload})
        assert created.status_code == 201
        job_id = created.json()["job_id"]
        assert client.get(f"/api/jobs/{job_id}").json()["status"] == "queued"

        assert client.app.state.worker.run_once() is True
        status = client.get(f"/api/jobs/{job_id}")
        delivered = client.get(f"/api/jobs/{job_id}/download")

    body = status.json()
    assert body["status"] == "ready"
    assert body["progress"] == 100
    assert body["download_available"] is True
    assert body["expires_at"]
    assert delivered.status_code == 200
    assert delivered.content == b"fake:https://public.example/media"
    assert extension in delivered.headers["content-disposition"]
    assert captured[-1]["noplaylist"] is True
    if payload["media_type"] == "video":
        assert "height<=720" in captured[-1]["format"]
    else:
        assert captured[-1]["format"] == "bestaudio/best"


def test_fifo_worker_continues_after_failed_job(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_app(monkeypatch, tmp_path)
    install_media_fake(monkeypatch)

    with TestClient(create_app()) as client:
        first = client.post(
            "/api/jobs",
            json={"url": "https://public.example/fail", "media_type": "video", "quality": "best"},
        ).json()["job_id"]
        second = client.post(
            "/api/jobs",
            json={"url": "https://public.example/ok", "media_type": "video", "quality": "best"},
        ).json()["job_id"]

        assert client.app.state.worker.run_once() is True
        assert client.app.state.repository.get(first).status is JobStatus.ERROR
        assert client.app.state.repository.get(second).status is JobStatus.QUEUED
        assert client.app.state.worker.run_once() is True
        assert client.app.state.repository.get(second).status is JobStatus.READY


def test_playlist_partial_success_creates_deliverable_zip_and_sanitized_summary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_app(monkeypatch, tmp_path)
    install_media_fake(
        monkeypatch,
        playlist_entries=[
            {"url": "https://public.example/ok", "title": "../Track\r\n"},
            {"url": "https://public.example/fail", "title": "Broken"},
        ],
    )

    with TestClient(create_app()) as client:
        created = client.post(
            "/api/jobs",
            json={
                "url": "https://public.example/playlist",
                "media_type": "audio",
                "audio_format": "mp3",
                "is_playlist": True,
            },
        )
        job_id = created.json()["job_id"]
        assert client.app.state.worker.run_once() is True
        status = client.get(f"/api/jobs/{job_id}")
        delivered = client.get(f"/api/jobs/{job_id}/download")

    body = status.json()
    assert body["status"] == "ready"
    assert body["playlist_total"] == 2
    assert body["playlist_completed"] == 1
    assert body["playlist_failed"] == 1
    assert body["playlist_failure_summary"] == "1 de 2 itens falharam"
    archive = tmp_path / "partial.zip"
    archive.write_bytes(delivered.content)
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.testzip() is None
        assert bundle.namelist() == ["Track.mp3"]


def test_playlist_total_failure_is_error_without_empty_zip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_app(monkeypatch, tmp_path)
    install_media_fake(
        monkeypatch,
        playlist_entries=[{"url": "https://public.example/fail", "title": "Broken"}],
    )

    with TestClient(create_app()) as client:
        job_id = client.post(
            "/api/jobs",
            json={
                "url": "https://public.example/playlist",
                "media_type": "video",
                "quality": "best",
                "is_playlist": True,
            },
        ).json()["job_id"]
        assert client.app.state.worker.run_once() is True
        status = client.get(f"/api/jobs/{job_id}")
        delivered = client.get(f"/api/jobs/{job_id}/download")
        job_dir = client.app.state.storage.job_dir(job_id)

    assert status.json()["status"] == "error"
    assert status.json()["playlist_completed"] == 0
    assert delivered.status_code == 409
    assert not list(job_dir.glob("*.zip"))


def test_ttl_cleanup_and_restart_reconciliation_share_persistent_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configure_app(monkeypatch, tmp_path, ttl_minutes=1)
    install_media_fake(monkeypatch)
    application = create_app()

    with TestClient(application) as client:
        ready_id = client.post(
            "/api/jobs",
            json={"url": "https://public.example/ready", "media_type": "video", "quality": "best"},
        ).json()["job_id"]
        assert client.app.state.worker.run_once() is True
        ready = client.app.state.repository.get(ready_id)
        assert ready is not None and ready.expires_at is not None and ready.finished_at is not None
        assert (
            timedelta(seconds=59) <= ready.expires_at - ready.finished_at <= timedelta(seconds=61)
        )

        interrupted = client.app.state.repository.create(
            "https://public.example/interrupted", media_type="video", quality="best"
        )
        client.app.state.repository.transition(interrupted.id, JobStatus.PREPARING)
        partial = client.app.state.storage.create(interrupted.id) / "media.part"
        partial.write_bytes(b"partial")
        client.app.state.repository.update(ready_id, expires_at=utc_now() - timedelta(seconds=1))

    restarted = create_app()
    with TestClient(restarted) as client:
        recovered = client.app.state.repository.get(interrupted.id)
        expired = client.app.state.repository.get(ready_id)
        assert recovered is not None and recovered.status is JobStatus.QUEUED
        assert not partial.exists()
        assert expired is not None and expired.status is JobStatus.EXPIRED
        assert client.get(f"/api/jobs/{ready_id}/download").status_code == 410
