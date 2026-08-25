from __future__ import annotations

import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from yt_dlp.utils import DownloadError

import app.downloader as downloader_module
from app.database import Database
from app.downloader import DownloadPipeline, DownloadPipelineError
from app.jobs import DownloadJob, JobRepository, JobStatus
from app.worker import SequentialWorker


@pytest.fixture
def repository(tmp_path: Path) -> JobRepository:
    database = Database(tmp_path / "jobs.sqlite3")
    database.initialize()
    return JobRepository(database)


def playlist_job(
    repository: JobRepository,
    *,
    media_type: str = "video",
    quality: str | None = "720",
    audio_format: str | None = None,
) -> DownloadJob:
    repository.create(
        "https://public.example/playlist",
        media_type=media_type,
        quality=quality,
        audio_format=audio_format,
        is_playlist=True,
    )
    job = repository.reserve_next()
    assert job is not None
    return job


def install_playlist_fake(
    monkeypatch: pytest.MonkeyPatch,
    entries: list[object],
    *,
    extension: str = "mp4",
) -> list[dict[str, Any]]:
    captured: list[dict[str, Any]] = []

    class FakeYDL:
        def __init__(self, options: dict[str, Any]) -> None:
            self.options = options

        def extract_info(self, url: str, *, download: bool) -> dict[str, object]:
            if not download:
                return {"title": "../Minha/Playlist\r\n", "entries": iter(entries)}
            if url.endswith("/fail"):
                raise DownloadError("private extractor failure")
            self.options["progress_hooks"][0](
                {"status": "downloading", "downloaded_bytes": 1, "total_bytes": 2}
            )
            self.options["postprocessor_hooks"][0]({"status": "started"})
            output = Path(str(self.options["outtmpl"]).replace("%(ext)s", extension))
            output.write_bytes(url.encode())
            return {"id": url.rsplit("/", 1)[-1]}

    @contextmanager
    def fake_safe(options: dict[str, Any]) -> Iterator[FakeYDL]:
        captured.append(options)
        yield FakeYDL(options)

    monkeypatch.setattr(downloader_module, "safe_youtube_dl", fake_safe)
    monkeypatch.setattr(downloader_module, "validate_public_url", lambda url: url)
    return captured


def test_video_playlist_creates_valid_safe_zip_with_deterministic_duplicates(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries = [
        {"url": "https://public.example/one", "title": "../Same\r\nName"},
        {"webpage_url": "https://public.example/two", "title": "../Same\r\nName"},
    ]
    captured = install_playlist_fake(monkeypatch, entries)
    job = playlist_job(repository)
    original_update = repository.update
    second_item_states: list[JobStatus] = []
    second_item_progress: list[float] = []

    def observing_update(job_id: str, **changes: Any) -> DownloadJob:
        if changes.get("message") in {
            "Baixando item 2 de 2",
            "Processando item 2 de 2",
        }:
            current = repository.get(job_id)
            assert current is not None
            second_item_states.append(current.status)
            progress = changes.get("progress")
            if isinstance(progress, float):
                second_item_progress.append(progress)
        return original_update(job_id, **changes)

    monkeypatch.setattr(repository, "update", observing_update)

    result = DownloadPipeline(repository, tmp_path).process(job)

    assert result.status is JobStatus.READY
    assert (result.playlist_total, result.playlist_completed, result.playlist_failed) == (2, 2, 0)
    assert result.result_path is not None
    assert result.result_name == "Minha_Playlist.zip"
    with zipfile.ZipFile(result.result_path) as bundle:
        assert bundle.namelist() == ["Same_Name.mp4", "Same_Name (2).mp4"]
        assert bundle.testzip() is None
    assert not (tmp_path / "jobs" / job.id / "items").exists()
    assert captured[0]["noplaylist"] is False
    assert all(options["noplaylist"] is True for options in captured[1:])
    assert all(options["format"].startswith("bestvideo") for options in captured[1:])
    assert second_item_states and set(second_item_states) == {JobStatus.DOWNLOADING}
    assert 75.0 in second_item_progress


def test_audio_playlist_partial_success_is_ready_with_summary(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = install_playlist_fake(
        monkeypatch,
        [
            {"url": "https://public.example/ok", "title": "Audio"},
            {"url": "https://public.example/fail", "title": "Broken"},
        ],
        extension="m4a",
    )
    job = playlist_job(repository, media_type="audio", quality=None, audio_format="m4a")

    result = DownloadPipeline(repository, tmp_path).process(job)

    assert result.status is JobStatus.READY
    assert (result.playlist_total, result.playlist_completed, result.playlist_failed) == (2, 1, 1)
    assert result.playlist_failure_summary == "1 de 2 itens falharam"
    assert result.message == "Pronto com falhas"
    assert result.progress == 100
    assert captured[1]["format"] == "bestaudio/best"
    assert captured[1]["postprocessors"] == [{"key": "FFmpegExtractAudio", "preferredcodec": "m4a"}]


def test_zero_success_playlist_becomes_error_and_worker_continues(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_playlist_fake(
        monkeypatch,
        [
            {"url": "https://public.example/fail", "title": "Broken"},
            {"id": "missing-url"},
        ],
    )
    first = repository.create(
        "https://public.example/playlist",
        media_type="video",
        quality="best",
        is_playlist=True,
    )
    second = repository.create(
        "https://public.example/individual", media_type="video", quality="best"
    )
    pipeline = DownloadPipeline(repository, tmp_path)
    original_process = pipeline.process

    def process(job: DownloadJob) -> DownloadJob:
        if job.id == second.id:
            repository.transition(job.id, JobStatus.DOWNLOADING)
            repository.transition(job.id, JobStatus.PROCESSING)
            return repository.transition(job.id, JobStatus.READY)
        return original_process(job)

    monkeypatch.setattr(pipeline, "process", process)
    worker = SequentialWorker(repository, pipeline)

    assert worker.run_once() is True
    failed = repository.get(first.id)
    assert failed is not None
    assert failed.status is JobStatus.ERROR
    assert (failed.playlist_total, failed.playlist_completed, failed.playlist_failed) == (2, 0, 2)
    assert failed.result_path is None
    assert not list((tmp_path / "jobs" / first.id).glob("*.zip"))

    assert worker.run_once() is True
    assert repository.get(second.id).status is JobStatus.READY  # type: ignore[union-attr]


def test_invalid_archive_is_removed_and_intermediates_are_preserved(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_playlist_fake(
        monkeypatch,
        [{"url": "https://public.example/one", "title": "One"}],
    )
    job = playlist_job(repository)
    monkeypatch.setattr(zipfile.ZipFile, "testzip", lambda self: "corrupt-member")

    with pytest.raises(DownloadPipelineError, match="archive validation"):
        DownloadPipeline(repository, tmp_path).process(job)

    job_dir = tmp_path / "jobs" / job.id
    assert list(job_dir.glob("*.zip")) == []
    assert (job_dir / "items" / "00001" / "media.mp4").is_file()
