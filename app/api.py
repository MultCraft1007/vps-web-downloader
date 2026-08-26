"""HTTP API for metadata analysis and persisted download jobs."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, StrictBool
from starlette.concurrency import run_in_threadpool

from app.analyzer import (
    AnalysisResult,
    InaccessibleMediaError,
    InternalAnalysisError,
    UnsupportedURLError,
    YtDlpAnalyzer,
)
from app.capacity import QueueCapacityError
from app.config import Settings
from app.errors import ErrorCode, classify_exception, has_nested_exception, public_error
from app.filenames import sanitize_filename
from app.jobs import DownloadJob, JobRepository, JobStatus, utc_now
from app.media import parse_audio_format, parse_video_quality
from app.rate_limit import InMemoryRateLimiter, client_identifier
from app.security import (
    BlockedDestinationError,
    DestinationResolutionError,
    InvalidURLError,
    validate_public_url,
)
from app.storage import JobStorage

router = APIRouter(prefix="/api", tags=["analysis"])


class AnalyzeRequest(BaseModel):
    url: str


class CreateJobRequest(BaseModel):
    """The complete and intentionally small public job-creation contract."""

    model_config = ConfigDict(extra="forbid")

    url: str
    media_type: Literal["video", "audio"]
    quality: str | None = None
    audio_format: str | None = None
    is_playlist: StrictBool = False


class CreateJobResponse(BaseModel):
    job_id: str
    status: Literal["queued"]


class JobStatusResponse(BaseModel):
    job_id: str
    status: JobStatus
    progress: float | None
    message: str | None
    download_available: bool
    expires_at: datetime | None
    playlist_total: int | None = None
    playlist_completed: int | None = None
    playlist_failed: int | None = None
    playlist_failure_summary: str | None


def get_analyzer() -> YtDlpAnalyzer:
    return YtDlpAnalyzer()


def get_repository(request: Request) -> JobRepository:
    """Resolve the app-owned repository while remaining dependency-override friendly."""

    repository = getattr(request.app.state, "repository", None)
    if not isinstance(repository, JobRepository):
        raise RuntimeError("application repository is not initialized")
    return repository


def get_storage(request: Request) -> JobStorage:
    storage = getattr(request.app.state, "storage", None)
    if not isinstance(storage, JobStorage):
        pipeline = getattr(request.app.state, "pipeline", None)
        storage = getattr(pipeline, "storage", None)
    if not isinstance(storage, JobStorage):
        raise RuntimeError("application storage is not initialized")
    return storage


def _public_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _settings(request: Request) -> Settings | None:
    settings = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, Settings) else None


def _enforce_rate_limit(request: Request, bucket: Literal["analyze", "jobs"]) -> None:
    settings = _settings(request)
    limiter = getattr(request.app.state, "rate_limiter", None)
    if not isinstance(limiter, InMemoryRateLimiter):
        limiter = InMemoryRateLimiter()
        request.app.state.rate_limiter = limiter
    if settings is None:
        limit = 10 if bucket == "analyze" else 5
        trust_proxy_headers = False
        trusted_proxy_hosts: tuple[str, ...] = ("127.0.0.1", "::1")
    else:
        limit = (
            settings.analyze_rate_limit_per_minute
            if bucket == "analyze"
            else settings.job_rate_limit_per_minute
        )
        trust_proxy_headers = settings.trust_proxy_headers
        trusted_proxy_hosts = settings.trusted_proxy_hosts
    client_id = client_identifier(
        request,
        trust_proxy_headers=trust_proxy_headers,
        trusted_proxy_hosts=trusted_proxy_hosts,
    )
    decision = limiter.check(bucket, client_id, limit=limit)
    if not decision.allowed:
        error = public_error(ErrorCode.RATE_LIMITED)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": error.code.value, "message": error.message},
            headers={"Retry-After": str(decision.retry_after)},
        )


def _validate_url(url: str) -> str:
    try:
        return validate_public_url(url)
    except DestinationResolutionError as exc:
        raise _public_error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "unresolvable_destination",
            "Não foi possível resolver o destino informado.",
        ) from exc
    except InvalidURLError as exc:
        raise _public_error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid_url",
            "Informe uma URL HTTP ou HTTPS válida.",
        ) from exc
    except BlockedDestinationError as exc:
        raise _public_error(
            status.HTTP_403_FORBIDDEN,
            "blocked_destination",
            "O destino informado não é permitido.",
        ) from exc


def _classified_analysis_error(exc: Exception, default: ErrorCode) -> HTTPException:
    error = classify_exception(exc, default=default)
    status_codes = {
        ErrorCode.AUTHENTICATION_REQUIRED: status.HTTP_403_FORBIDDEN,
        ErrorCode.UNSUPPORTED_CONTENT: status.HTTP_422_UNPROCESSABLE_CONTENT,
        ErrorCode.UNAVAILABLE_CONTENT: status.HTTP_502_BAD_GATEWAY,
        ErrorCode.DOWNLOAD_FAILED: status.HTTP_502_BAD_GATEWAY,
        ErrorCode.PROCESSING_FAILED: status.HTTP_500_INTERNAL_SERVER_ERROR,
        ErrorCode.INTERNAL_ERROR: status.HTTP_500_INTERNAL_SERVER_ERROR,
    }
    return _public_error(status_codes[error.code], error.code.value, error.message)


@router.post("/analyze", response_model=None)
async def analyze_url(
    payload: AnalyzeRequest,
    request: Request,
    analyzer: Annotated[YtDlpAnalyzer, Depends(get_analyzer)],
) -> AnalysisResult:
    _enforce_rate_limit(request, "analyze")
    safe_url = await run_in_threadpool(_validate_url, payload.url)

    try:
        return await run_in_threadpool(analyzer.analyze, safe_url)
    except BlockedDestinationError as exc:
        raise _public_error(
            status.HTTP_403_FORBIDDEN,
            "blocked_destination",
            "O destino informado não é permitido.",
        ) from exc
    except DestinationResolutionError as exc:
        raise _public_error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "unresolvable_destination",
            "Não foi possível resolver o destino informado.",
        ) from exc
    except UnsupportedURLError as exc:
        if has_nested_exception(exc):
            raise _classified_analysis_error(exc, ErrorCode.UNSUPPORTED_CONTENT) from exc
        raise _public_error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "unsupported_url",
            "A URL não é suportada.",
        ) from exc
    except InaccessibleMediaError as exc:
        if has_nested_exception(exc):
            raise _classified_analysis_error(exc, ErrorCode.UNAVAILABLE_CONTENT) from exc
        raise _public_error(
            status.HTTP_502_BAD_GATEWAY,
            "inaccessible_media",
            "Não foi possível acessar o conteúdo.",
        ) from exc
    except InternalAnalysisError as exc:
        if has_nested_exception(exc):
            raise _classified_analysis_error(exc, ErrorCode.INTERNAL_ERROR) from exc
        raise _public_error(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "analysis_error",
            "Não foi possível analisar a URL.",
        ) from exc


def _validate_job_choices(payload: CreateJobRequest) -> tuple[str | None, str | None]:
    if payload.media_type == "video":
        if payload.quality is None or payload.audio_format is not None:
            raise _public_error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "invalid_options",
                "Informe somente uma qualidade válida para vídeo.",
            )
        try:
            return parse_video_quality(payload.quality).value, None
        except ValueError as exc:
            raise _public_error(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "invalid_quality",
                "A qualidade de vídeo informada não é permitida.",
            ) from exc

    if payload.audio_format is None or payload.quality is not None:
        raise _public_error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid_options",
            "Informe somente um formato válido para áudio.",
        )
    try:
        return None, parse_audio_format(payload.audio_format).value
    except ValueError as exc:
        raise _public_error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid_audio_format",
            "O formato de áudio informado não é permitido.",
        ) from exc


@router.post(
    "/jobs",
    response_model=CreateJobResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["jobs"],
)
async def create_job(
    payload: CreateJobRequest,
    request: Request,
    repository: Annotated[JobRepository, Depends(get_repository)],
) -> CreateJobResponse:
    _enforce_rate_limit(request, "jobs")
    quality, audio_format = _validate_job_choices(payload)
    safe_url = await run_in_threadpool(_validate_url, payload.url)
    settings = _settings(request)
    max_queue_size = settings.max_queue_size if settings is not None else 10
    try:
        job = await run_in_threadpool(
            repository.create_with_capacity,
            safe_url,
            max_pending=max_queue_size,
            media_type=payload.media_type,
            quality=quality,
            audio_format=audio_format,
            is_playlist=payload.is_playlist,
        )
    except QueueCapacityError as exc:
        error = public_error(ErrorCode.QUEUE_FULL)
        raise _public_error(
            status.HTTP_503_SERVICE_UNAVAILABLE, error.code.value, error.message
        ) from exc
    return CreateJobResponse(job_id=job.id, status="queued")


def _is_expired(job: DownloadJob) -> bool:
    return job.status is JobStatus.EXPIRED or (
        job.status is JobStatus.READY and job.expires_at is not None and job.expires_at <= utc_now()
    )


def _download_available(job: DownloadJob, storage: JobStorage) -> bool:
    return (
        job.status is JobStatus.READY
        and not _is_expired(job)
        and storage.result(job.id, job.result_path) is not None
    )


def _safe_job_error(job: DownloadJob) -> tuple[str, str]:
    try:
        code = ErrorCode(job.error) if job.error is not None else ErrorCode.PROCESSING_FAILED
    except (TypeError, ValueError):
        code = ErrorCode.PROCESSING_FAILED
    error = public_error(code)
    return error.code.value, error.message


@router.get(
    "/jobs/{job_id}",
    response_model=None,
    tags=["jobs"],
)
async def get_job_status(
    job_id: str,
    repository: Annotated[JobRepository, Depends(get_repository)],
    storage: Annotated[JobStorage, Depends(get_storage)],
) -> dict[str, object]:
    job = await run_in_threadpool(repository.get, job_id)
    if job is None:
        raise _public_error(
            status.HTTP_404_NOT_FOUND,
            "job_not_found",
            "Job não encontrado.",
        )

    message = job.message
    response: dict[str, object] = {
        "job_id": job.id,
        "status": job.status,
        "progress": job.progress,
        "message": message,
        "download_available": _download_available(job, storage),
    }
    if job.status is JobStatus.ERROR:
        error_code, error_message = _safe_job_error(job)
        response["error_code"] = error_code
        response["message"] = error_message
    if job.expires_at is not None:
        response["expires_at"] = job.expires_at.isoformat()
    if job.is_playlist:
        response.update(
            playlist_total=job.playlist_total,
            playlist_completed=job.playlist_completed,
            playlist_failed=job.playlist_failed,
            playlist_failure_summary=job.playlist_failure_summary,
        )
    return response


@router.get("/jobs/{job_id}/download", response_class=FileResponse, tags=["jobs"])
async def download_job_result(
    job_id: str,
    repository: Annotated[JobRepository, Depends(get_repository)],
    storage: Annotated[JobStorage, Depends(get_storage)],
) -> FileResponse:
    job = await run_in_threadpool(repository.get, job_id)
    if job is None:
        raise _public_error(status.HTTP_404_NOT_FOUND, "job_not_found", "Job não encontrado.")
    if _is_expired(job):
        raise _public_error(status.HTTP_410_GONE, "job_expired", "O resultado expirou.")
    if job.status is not JobStatus.READY:
        raise _public_error(
            status.HTTP_409_CONFLICT,
            "job_not_ready",
            "O resultado ainda não está disponível.",
        )
    result = await run_in_threadpool(storage.result, job.id, job.result_path)
    if result is None:
        raise _public_error(
            status.HTTP_404_NOT_FOUND,
            "result_not_found",
            "O arquivo do resultado não foi encontrado.",
        )
    filename = sanitize_filename(job.result_name, fallback="download")
    return FileResponse(result, filename=filename, media_type="application/octet-stream")
