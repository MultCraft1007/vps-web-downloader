from __future__ import annotations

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


@pytest.fixture
def repository(tmp_path: Path) -> JobRepository:
    database = Database(tmp_path / "jobs.sqlite3")
    database.initialize()
    return JobRepository(database)


def reserved_job(
    repository: JobRepository,
    *,
    media_type: str = "video",
    quality: str | None = "720",
    audio_format: str | None = None,
) -> DownloadJob:
    repository.create(
        "https://example.com/media",
        media_type=media_type,
        quality=quality,
        audio_format=audio_format,
    )
    job = repository.reserve_next()
    assert job is not None
    return job


class FakeYDL:
    def __init__(
        self,
        options: dict[str, Any],
        *,
        extension: str = "mp4",
        fail: bool = False,
        progress: dict[str, Any] | None = None,
        postprocess: bool = True,
        title: str | None = None,
    ) -> None:
        self.options = options
        self.extension = extension
        self.fail = fail
        self.progress = progress
        self.postprocess = postprocess
        self.title = title

    def extract_info(self, url: str, *, download: bool) -> dict[str, str]:
        assert url == "https://example.com/media"
        assert download is True
        if self.fail:
            raise DownloadError("ffmpeg is not installed")
        if self.progress is not None:
            self.options["progress_hooks"][0](self.progress)
        if self.postprocess:
            self.options["postprocessor_hooks"][0]({"status": "started"})
        output = Path(str(self.options["outtmpl"]).replace("%(ext)s", self.extension))
        output.write_bytes(b"result")
        result = {"id": "one"}
        if self.title is not None:
            result["title"] = self.title
        return result


def install_fake(
    monkeypatch: pytest.MonkeyPatch,
    *,
    extension: str = "mp4",
    fail: bool = False,
    progress: dict[str, Any] | None = None,
    postprocess: bool = True,
    title: str | None = None,
) -> list[dict[str, Any]]:
    captured: list[dict[str, Any]] = []

    @contextmanager
    def fake_safe(options: dict[str, Any]) -> Iterator[FakeYDL]:
        captured.append(options)
        yield FakeYDL(
            options,
            extension=extension,
            fail=fail,
            progress=progress,
            postprocess=postprocess,
            title=title,
        )

    monkeypatch.setattr(downloader_module, "safe_youtube_dl", fake_safe)
    return captured


@pytest.mark.parametrize(
    ("quality", "selector"),
    [
        ("best", "bestvideo+bestaudio/best"),
        ("1080", "bestvideo[height<=1080]+bestaudio/best[height<=1080]"),
        ("720", "bestvideo[height<=720]+bestaudio/best[height<=720]"),
    ],
)
def test_video_pipeline_uses_controlled_selector_and_isolated_output(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
    quality: str,
    selector: str,
) -> None:
    captured = install_fake(monkeypatch)
    job = reserved_job(repository, quality=quality)

    result = DownloadPipeline(repository, tmp_path).process(job)

    assert captured[0]["format"] == selector
    assert captured[0]["noplaylist"] is True
    assert captured[0]["outtmpl"] == str(tmp_path / "jobs" / job.id / "media.%(ext)s")
    assert result.status is JobStatus.READY
    assert result.progress == 100
    assert result.result_name == "media.mp4"
    assert result.result_path is not None and Path(result.result_path).is_file()


@pytest.mark.parametrize("audio_format", ["mp3", "m4a", "opus"])
def test_audio_conversion_uses_best_source_and_requested_postprocessor(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
    audio_format: str,
) -> None:
    captured = install_fake(monkeypatch, extension=audio_format)
    job = reserved_job(repository, media_type="audio", quality=None, audio_format=audio_format)

    result = DownloadPipeline(repository, tmp_path).process(job)

    assert captured[0]["format"] == "bestaudio/best"
    assert captured[0]["postprocessors"] == [
        {"key": "FFmpegExtractAudio", "preferredcodec": audio_format}
    ]
    assert result.result_name == f"media.{audio_format}"


def test_audio_best_does_not_force_conversion(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = install_fake(monkeypatch, extension="webm")
    job = reserved_job(repository, media_type="audio", quality=None, audio_format="best")

    result = DownloadPipeline(repository, tmp_path).process(job)

    assert captured[0]["format"] == "bestaudio/best"
    assert "postprocessors" not in captured[0]
    assert result.result_name == "media.webm"


def test_individual_download_uses_sanitized_extracted_title_as_result_name(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake(monkeypatch, title="../Meu: Vídeo?\r\n")
    job = reserved_job(repository)

    result = DownloadPipeline(repository, tmp_path).process(job)

    assert result.result_name == "Meu_ Vídeo.mp4"


def test_individual_download_does_not_duplicate_title_extension(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake(monkeypatch, title="Meu Vídeo.MP4")
    job = reserved_job(repository)

    result = DownloadPipeline(repository, tmp_path).process(job)

    assert result.result_name == "Meu Vídeo.MP4"


def test_ffmpeg_location_is_backend_controlled(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = install_fake(monkeypatch)
    job = reserved_job(repository)

    DownloadPipeline(repository, tmp_path, ffmpeg_location=tmp_path / "ffmpeg").process(job)

    assert captured[0]["ffmpeg_location"] == str((tmp_path / "ffmpeg").resolve())


def test_known_progress_is_persisted_before_completion(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: list[tuple[JobStatus, float | None]] = []
    job = reserved_job(repository)

    class ObservingYDL(FakeYDL):
        def extract_info(self, url: str, *, download: bool) -> dict[str, str]:
            self.options["progress_hooks"][0](
                {"status": "downloading", "downloaded_bytes": 25, "total_bytes": 100}
            )
            current = repository.get(job.id)
            assert current is not None
            observed.append((current.status, current.progress))
            return super().extract_info(url, download=download)

    @contextmanager
    def fake_safe(options: dict[str, Any]) -> Iterator[ObservingYDL]:
        yield ObservingYDL(options)

    monkeypatch.setattr(downloader_module, "safe_youtube_dl", fake_safe)
    DownloadPipeline(repository, tmp_path).process(job)

    assert observed == [(JobStatus.DOWNLOADING, 25.0)]


def test_unknown_progress_is_none_and_processing_is_distinct(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    states: list[tuple[JobStatus, float | None]] = []
    job = reserved_job(repository)

    class ObservingYDL(FakeYDL):
        def extract_info(self, url: str, *, download: bool) -> dict[str, str]:
            self.options["progress_hooks"][0]({"status": "downloading", "downloaded_bytes": 25})
            current = repository.get(job.id)
            assert current is not None
            states.append((current.status, current.progress))
            self.options["postprocessor_hooks"][0]({"status": "started"})
            current = repository.get(job.id)
            assert current is not None
            states.append((current.status, current.progress))
            output = Path(str(self.options["outtmpl"]).replace("%(ext)s", "mp4"))
            output.write_bytes(b"result")
            return {"id": "one"}

    @contextmanager
    def fake_safe(options: dict[str, Any]) -> Iterator[ObservingYDL]:
        yield ObservingYDL(options)

    monkeypatch.setattr(downloader_module, "safe_youtube_dl", fake_safe)
    DownloadPipeline(repository, tmp_path).process(job)

    assert states == [
        (JobStatus.DOWNLOADING, None),
        (JobStatus.PROCESSING, None),
    ]


def test_progress_hook_failure_does_not_break_download(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake(
        monkeypatch,
        progress={"status": "downloading", "downloaded_bytes": 1, "total_bytes": 2},
    )
    job = reserved_job(repository)
    original_update = repository.update
    attempts = 0

    def flaky_update(job_id: str, **changes: Any) -> DownloadJob:
        nonlocal attempts
        if changes.get("message") == "Baixando" and attempts == 0:
            attempts += 1
            raise RuntimeError("database temporarily busy")
        return original_update(job_id, **changes)

    monkeypatch.setattr(repository, "update", flaky_update)

    result = DownloadPipeline(repository, tmp_path).process(job)

    assert attempts == 1
    assert result.status is JobStatus.READY


def test_missing_postprocess_hook_still_transitions_processing(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake(monkeypatch, postprocess=False)
    job = reserved_job(repository)

    result = DownloadPipeline(repository, tmp_path).process(job)

    assert result.status is JobStatus.READY


def test_path_escape_and_ambiguous_output_are_rejected(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline = DownloadPipeline(repository, tmp_path)
    with pytest.raises(DownloadPipelineError, match="storage"):
        pipeline._job_directory("../escape")

    job = reserved_job(repository)

    @contextmanager
    def fake_safe(options: dict[str, Any]) -> Iterator[FakeYDL]:
        class AmbiguousYDL(FakeYDL):
            def extract_info(self, url: str, *, download: bool) -> dict[str, str]:
                directory = Path(options["outtmpl"]).parent
                (directory / "media.mp4").write_bytes(b"one")
                (directory / "media.webm").write_bytes(b"two")
                return {"id": "one"}

        yield AmbiguousYDL(options, postprocess=False)

    monkeypatch.setattr(downloader_module, "safe_youtube_dl", fake_safe)
    with pytest.raises(DownloadPipelineError, match="ambiguous"):
        pipeline.process(job)


def test_yt_dlp_ffmpeg_failure_is_sanitized(
    tmp_path: Path,
    repository: JobRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake(monkeypatch, fail=True)
    job = reserved_job(repository)

    with pytest.raises(DownloadPipelineError, match="media processing failed") as caught:
        DownloadPipeline(repository, tmp_path).process(job)

    assert "ffmpeg" not in str(caught.value).lower()
