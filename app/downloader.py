"""Controlled yt-dlp pipelines for individual media and playlists."""

from __future__ import annotations

import logging
import shutil
import zipfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from yt_dlp.utils import DownloadError  # type: ignore[import-untyped]

from app.analyzer import playlist_entry_url, safe_youtube_dl
from app.filenames import sanitize_filename
from app.jobs import DownloadJob, JobRepository, JobStatus
from app.media import (
    AudioFormat,
    audio_download_options,
    parse_audio_format,
    parse_video_quality,
    video_format_selector,
)
from app.security import validate_public_url
from app.storage import JobStorage, StoragePathError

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
    """Process one reserved job using backend-owned yt-dlp options."""

    def __init__(
        self,
        repository: JobRepository,
        data_dir: Path | str | JobStorage | None = None,
        *,
        storage: JobStorage | None = None,
        ffmpeg_location: Path | str | None = None,
    ) -> None:
        self.repository = repository
        if storage is not None and data_dir is not None:
            raise ValueError("provide data_dir or storage, not both")
        if storage is not None:
            configured_storage = storage
        elif isinstance(data_dir, JobStorage):
            configured_storage = data_dir
        elif data_dir is not None:
            configured_storage = JobStorage(data_dir)
        else:
            raise ValueError("data_dir or storage is required")
        self.storage = configured_storage
        self.data_dir = self.storage.data_dir
        self.ffmpeg_location = str(Path(ffmpeg_location).resolve()) if ffmpeg_location else None

    def process(self, job: DownloadJob) -> DownloadJob:
        """Process a PREPARING job through READY, or raise a safe domain error."""

        if job.status is not JobStatus.PREPARING:
            raise DownloadPipelineError("job is not ready for processing")
        try:
            self.storage.remove(job.id)
            job_dir = self.storage.create(job.id)
            return (
                self._process_playlist(job, job_dir)
                if job.is_playlist
                else self._process_one(job, job.source_url, job_dir)
            )
        except DownloadPipelineError:
            raise
        except DownloadError as exc:
            logger.warning("yt-dlp failed for job %s: %s", job.id, exc)
            raise DownloadPipelineError("media processing failed") from exc
        except Exception as exc:
            logger.exception("Unexpected download failure for job %s", job.id)
            raise DownloadPipelineError("media processing failed") from exc

    def _process_one(self, job: DownloadJob, url: str, job_dir: Path) -> DownloadJob:
        self.repository.transition(job.id, JobStatus.DOWNLOADING, message="Baixando")
        result, title = self._download_item(job, url, job_dir)
        self._ensure_processing(job.id)
        self.repository.update(
            job.id,
            result_path=str(result),
            result_name=self._result_name(result, title),
            progress=100.0,
        )
        return self.repository.transition(job.id, JobStatus.READY, message="Pronto")

    def _process_playlist(self, job: DownloadJob, job_dir: Path) -> DownloadJob:
        title, entries = self._enumerate_playlist(job.source_url)
        total = len(entries)
        if total == 0:
            self.repository.update(
                job.id,
                playlist_total=0,
                playlist_failure_summary="Nenhum item processável foi encontrado.",
            )
            raise DownloadPipelineError("playlist contains no processable entries")

        self.repository.update(job.id, playlist_total=total, progress=0.0)
        self.repository.transition(
            job.id, JobStatus.DOWNLOADING, message=f"Baixando item 1 de {total}"
        )
        completed: list[tuple[Path, str | None]] = []
        failed = 0
        items_dir = self.storage.resolve(job.id, "items")
        items_dir.mkdir()

        for index, entry in enumerate(entries, start=1):
            processed = len(completed) + failed
            self.repository.update(
                job.id,
                message=f"Baixando item {index} de {total}",
                progress=processed / total * 100.0,
            )
            try:
                if not isinstance(entry, Mapping):
                    raise DownloadPipelineError("playlist entry is unavailable")
                item_url = playlist_entry_url(entry)
                if item_url is None:
                    raise DownloadPipelineError("playlist entry has no public URL")
                safe_url = validate_public_url(item_url)
                item_dir = self.storage.resolve(job.id, f"items/{index:05d}")
                item_dir.mkdir()
                result, downloaded_title = self._download_item(
                    job,
                    safe_url,
                    item_dir,
                    progress_hook=self._playlist_progress_hook(
                        job.id, total=total, completed=processed, index=index
                    ),
                    postprocessor_hook=self._playlist_postprocessor_hook(
                        job.id, total=total, index=index
                    ),
                )
                item_title = entry.get("title")
                completed.append(
                    (
                        result,
                        item_title if isinstance(item_title, str) else downloaded_title,
                    )
                )
            except Exception:
                failed += 1
                logger.warning("Playlist item %s failed for job %s", index, job.id)

            done = len(completed) + failed
            summary = f"{failed} de {total} itens falharam" if failed else None
            self.repository.update(
                job.id,
                playlist_completed=len(completed),
                playlist_failed=failed,
                playlist_failure_summary=summary,
                progress=done / total * 100.0,
                message=f"Processados {done} de {total} itens",
            )

        if not completed:
            raise DownloadPipelineError("no playlist item could be processed")

        self._ensure_processing(job.id)
        self.repository.update(job.id, message="Criando arquivo ZIP")
        archive_name = sanitize_filename(f"{title or 'playlist'}.zip", fallback="playlist.zip")
        archive = self.storage.resolve(job.id, archive_name)
        self._create_validated_archive(job.id, archive, completed)

        try:
            if items_dir.is_dir() and self.storage.contains(job.id, items_dir):
                shutil.rmtree(items_dir)
        except OSError:
            logger.warning("Could not remove playlist intermediates for job %s", job.id)

        message = "Pronto com falhas" if failed else "Pronto"
        self.repository.update(
            job.id,
            result_path=str(archive),
            result_name=archive_name,
            progress=100.0,
        )
        return self.repository.transition(job.id, JobStatus.READY, message=message)

    def _enumerate_playlist(self, url: str) -> tuple[str | None, list[object]]:
        options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": True,
            "noplaylist": False,
        }
        with safe_youtube_dl(options) as ydl:
            info = ydl.extract_info(url, download=False)
            if not isinstance(info, Mapping):
                raise DownloadPipelineError("playlist metadata is invalid")
            raw_entries = info.get("entries")
            if raw_entries is None or isinstance(raw_entries, (str, bytes, Mapping)):
                entries: list[object] = []
            elif isinstance(raw_entries, Iterable):
                entries = list(raw_entries)
            else:
                entries = []
            title = info.get("title")
            return title if isinstance(title, str) else None, entries

    def _download_item(
        self,
        job: DownloadJob,
        url: str,
        directory: Path,
        *,
        progress_hook: Any | None = None,
        postprocessor_hook: Any | None = None,
    ) -> tuple[Path, str | None]:
        options = self._options(
            job,
            directory,
            progress_hook=progress_hook or self._progress_hook(job.id),
            postprocessor_hook=postprocessor_hook,
        )
        with safe_youtube_dl(options) as ydl:
            info = ydl.extract_info(url, download=True)
        title = info.get("title") if isinstance(info, Mapping) else None
        return self._find_result(directory, job), title if isinstance(title, str) else None

    @staticmethod
    def _result_name(result: Path, title: str | None) -> str:
        """Build a safe public filename from extracted media metadata."""

        safe_title = sanitize_filename(title, fallback="media")
        suffix = result.suffix
        if suffix and Path(safe_title).suffix.casefold() != suffix.casefold():
            safe_title = f"{safe_title}{suffix}"
        return sanitize_filename(safe_title, fallback=f"media{suffix}")

    def _options(
        self,
        job: DownloadJob,
        job_dir: Path,
        *,
        progress_hook: Any | None = None,
        postprocessor_hook: Any | None = None,
    ) -> dict[str, Any]:
        common: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "outtmpl": str(job_dir / "media.%(ext)s"),
            "progress_hooks": [progress_hook or self._progress_hook(job.id)],
            "postprocessor_hooks": [postprocessor_hook or self._postprocessor_hook(job.id)],
        }
        if self.ffmpeg_location is not None:
            common["ffmpeg_location"] = self.ffmpeg_location

        if job.media_type == "video":
            if job.quality is None:
                raise DownloadPipelineError("invalid video selection")
            common["format"] = video_format_selector(parse_video_quality(job.quality))
            return common
        if job.media_type == "audio":
            if job.audio_format is None:
                raise DownloadPipelineError("invalid audio selection")
            common.update(audio_download_options(parse_audio_format(job.audio_format)))
            return common
        raise DownloadPipelineError("invalid media type")

    def _progress_hook(self, job_id: str) -> Any:
        def hook(event: Mapping[str, Any]) -> None:
            try:
                if event.get("status") != "downloading":
                    return
                self.repository.update(
                    job_id,
                    progress=self._event_progress(event),
                    message="Baixando",
                )
            except Exception:
                logger.exception("Could not persist download progress for job %s", job_id)

        return hook

    def _playlist_progress_hook(
        self, job_id: str, *, total: int, completed: int, index: int
    ) -> Any:
        def hook(event: Mapping[str, Any]) -> None:
            try:
                if event.get("status") != "downloading":
                    return
                item_progress = self._event_progress(event)
                aggregate = completed / total * 100.0
                if item_progress is not None:
                    aggregate = (completed + item_progress / 100.0) / total * 100.0
                self.repository.update(
                    job_id,
                    progress=aggregate,
                    message=f"Baixando item {index} de {total}",
                )
            except Exception:
                logger.exception("Could not persist playlist progress for job %s", job_id)

        return hook

    def _postprocessor_hook(self, job_id: str) -> Any:
        def hook(event: Mapping[str, Any]) -> None:
            try:
                if event.get("status") in {"started", "processing"}:
                    self._ensure_processing(job_id)
            except Exception:
                logger.exception("Could not persist processing status for job %s", job_id)

        return hook

    def _playlist_postprocessor_hook(self, job_id: str, *, total: int, index: int) -> Any:
        def hook(event: Mapping[str, Any]) -> None:
            try:
                if event.get("status") in {"started", "processing"}:
                    self.repository.update(
                        job_id,
                        message=f"Processando item {index} de {total}",
                    )
            except Exception:
                logger.exception("Could not persist playlist processing for job %s", job_id)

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
        candidates = [
            path
            for path in job_dir.glob("media.*")
            if path.is_file()
            and path.suffix.lower() not in _IGNORED_SUFFIXES
            and self.storage.contains(job.id, path)
        ]
        if job.media_type == "audio" and job.audio_format not in {None, AudioFormat.BEST.value}:
            requested = [
                path for path in candidates if path.suffix.lower() == f".{job.audio_format}"
            ]
            if requested:
                candidates = requested
        if len(candidates) != 1:
            raise DownloadPipelineError("media output is missing or ambiguous")
        return candidates[0].resolve()

    def _create_validated_archive(
        self,
        job_id: str,
        archive: Path,
        completed: list[tuple[Path, str | None]],
    ) -> None:
        names: set[str] = set()
        try:
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
                for source, title in completed:
                    if not self.storage.contains(job_id, source):
                        raise DownloadPipelineError("playlist output escaped storage")
                    base = sanitize_filename(f"{title or 'item'}{source.suffix}")
                    member = self._deduplicate_name(base, names)
                    names.add(member.casefold())
                    bundle.write(source, arcname=member)

            with zipfile.ZipFile(archive, "r") as bundle:
                members = bundle.namelist()
                if not members or bundle.testzip() is not None:
                    raise DownloadPipelineError("playlist archive validation failed")
                if len(members) != len(set(name.casefold() for name in members)):
                    raise DownloadPipelineError("playlist archive names are ambiguous")
                if any("/" in name or "\\" in name or name in {".", ".."} for name in members):
                    raise DownloadPipelineError("playlist archive member is unsafe")
        except DownloadPipelineError:
            archive.unlink(missing_ok=True)
            raise
        except Exception as exc:
            archive.unlink(missing_ok=True)
            raise DownloadPipelineError("playlist archive validation failed") from exc

    @staticmethod
    def _deduplicate_name(base: str, used: set[str]) -> str:
        candidate = base
        suffix = Path(base).suffix
        stem = base[: -len(suffix)] if suffix else base
        index = 2
        while candidate.casefold() in used:
            candidate = sanitize_filename(f"{stem} ({index}){suffix}")
            index += 1
        return candidate

    @staticmethod
    def _event_progress(event: Mapping[str, Any]) -> float | None:
        downloaded = DownloadPipeline._number(event.get("downloaded_bytes"))
        total = DownloadPipeline._number(event.get("total_bytes"))
        if total is None:
            total = DownloadPipeline._number(event.get("total_bytes_estimate"))
        if downloaded is None or total is None or total <= 0:
            return None
        return min(100.0, max(0.0, downloaded / total * 100.0))

    @staticmethod
    def _number(value: object) -> float | None:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None

    def _job_directory(self, job_id: str) -> Path:
        """Compatibility helper retained for callers and storage-security tests."""

        try:
            return self.storage.job_dir(job_id)
        except StoragePathError as exc:
            raise DownloadPipelineError("invalid job storage location") from exc
