"""Controlled yt-dlp download pipelines for persisted jobs."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from yt_dlp.utils import DownloadError  # type: ignore[import-untyped]

from app.analyzer import safe_youtube_dl
from app.jobs import DownloadJob, JobRepository, JobStatus
from app.media import (
    AudioFormat,
    audio_download_options,
    parse_audio_format,
    parse_video_quality,
    video_format_selector,
)

logger = logging.getLogger(__name__)


class DownloadPipelineError(Exception):
    """A sanitized failure raised by the controlled download pipeline."""


_IGNORED_SUFFIXES = {
    ".part",
    ".ytdl",
    ".temp",
    ".tmp",
    ".json",
    ".description",
    ".vtt",
    ".srt",
    ".ass",
    ".lrc",
}


class DownloadPipeline:
    """Download one already-reserved job using backend-owned yt-dlp options."""

    def __init__(
        self,
        repository: JobRepository,
        data_dir: Path | str,
        *,
        ffmpeg_location: Path | str | None = None,
    ) -> None:
        self.repository = repository
        self.data_dir = Path(data_dir).resolve()
        self.ffmpeg_location = str(Path(ffmpeg_location).resolve()) if ffmpeg_location else None

    def process(self, job: DownloadJob) -> DownloadJob:
        """Process a PREPARING job through READY, or raise a safe domain error."""

        if job.status is not JobStatus.PREPARING:
            raise DownloadPipelineError("job is not ready for processing")
        try:
            job_dir = self._job_directory(job.id)
            job_dir.mkdir(parents=True, exist_ok=True)
            options = self._options(job, job_dir)
            self.repository.transition(job.id, JobStatus.DOWNLOADING, message="Baixando")
            with safe_youtube_dl(options) as ydl:
                ydl.extract_info(job.source_url, download=True)
            self._ensure_processing(job.id)
            result = self._find_result(job_dir, job)
            self.repository.update(
                job.id,
                result_path=str(result),
                result_name=result.name,
            )
            self.repository.update(job.id, progress=100.0)
            return self.repository.transition(job.id, JobStatus.READY, message="Pronto")
        except DownloadPipelineError:
            raise
        except DownloadError as exc:
            logger.warning("yt-dlp failed for job %s: %s", job.id, exc)
            raise DownloadPipelineError("media processing failed") from exc
        except Exception as exc:
            logger.exception("Unexpected download failure for job %s", job.id)
            raise DownloadPipelineError("media processing failed") from exc

    def _job_directory(self, job_id: str) -> Path:
        jobs_root = (self.data_dir / "jobs").resolve()
        candidate = (jobs_root / job_id).resolve()
        if candidate.parent != jobs_root:
            raise DownloadPipelineError("invalid job storage location")
        return candidate

    def _options(self, job: DownloadJob, job_dir: Path) -> dict[str, Any]:
        common: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "outtmpl": str(job_dir / "media.%(ext)s"),
            "progress_hooks": [self._progress_hook(job.id)],
            "postprocessor_hooks": [self._postprocessor_hook(job.id)],
        }
        if self.ffmpeg_location is not None:
            common["ffmpeg_location"] = self.ffmpeg_location

        if job.media_type == "video":
            if job.quality is None:
                raise DownloadPipelineError("invalid video selection")
            quality = parse_video_quality(job.quality)
            common["format"] = video_format_selector(quality)
            return common
        if job.media_type == "audio":
            if job.audio_format is None:
                raise DownloadPipelineError("invalid audio selection")
            audio_format = parse_audio_format(job.audio_format)
            common.update(audio_download_options(audio_format))
            return common
        raise DownloadPipelineError("invalid media type")

    def _progress_hook(self, job_id: str) -> Any:
        def hook(event: Mapping[str, Any]) -> None:
            try:
                if event.get("status") != "downloading":
                    return
                downloaded = self._number(event.get("downloaded_bytes"))
                total = self._number(event.get("total_bytes"))
                if total is None:
                    total = self._number(event.get("total_bytes_estimate"))
                progress = None
                if downloaded is not None and total is not None and total > 0:
                    progress = min(100.0, max(0.0, downloaded / total * 100.0))
                self.repository.update(job_id, progress=progress, message="Baixando")
            except Exception:
                logger.exception("Could not persist download progress for job %s", job_id)

        return hook

    def _postprocessor_hook(self, job_id: str) -> Any:
        def hook(event: Mapping[str, Any]) -> None:
            try:
                if event.get("status") not in {"started", "processing"}:
                    return
                self._ensure_processing(job_id)
            except Exception:
                logger.exception("Could not persist processing status for job %s", job_id)

        return hook

    def _ensure_processing(self, job_id: str) -> None:
        current = self.repository.get(job_id)
        if current is None:
            raise DownloadPipelineError("job no longer exists")
        if current.status is JobStatus.DOWNLOADING:
            self.repository.transition(job_id, JobStatus.PROCESSING, message="Processando")
        elif current.status is JobStatus.PROCESSING:
            self.repository.update(job_id, message="Processando")
        else:
            raise DownloadPipelineError("invalid processing state")

    def _find_result(self, job_dir: Path, job: DownloadJob) -> Path:
        resolved_dir = job_dir.resolve()
        candidates = [
            path.resolve()
            for path in job_dir.glob("media.*")
            if path.is_file() and path.suffix.lower() not in _IGNORED_SUFFIXES
        ]
        candidates = [path for path in candidates if path.parent == resolved_dir]
        if job.media_type == "audio" and job.audio_format not in {None, AudioFormat.BEST.value}:
            requested = [
                path for path in candidates if path.suffix.lower() == f".{job.audio_format}"
            ]
            if requested:
                candidates = requested
        if len(candidates) != 1:
            raise DownloadPipelineError("media output is missing or ambiguous")
        return candidates[0]

    @staticmethod
    def _number(value: object) -> float | None:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None
