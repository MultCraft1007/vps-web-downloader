"""Stable public error categories separated from internal diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ErrorCode(StrEnum):
    INVALID_URL = "invalid_url"
    BLOCKED_DESTINATION = "blocked_destination"
    UNSUPPORTED_CONTENT = "unsupported_content"
    UNAVAILABLE_CONTENT = "unavailable_content"
    AUTHENTICATION_REQUIRED = "authentication_required"
    DOWNLOAD_FAILED = "download_failed"
    PROCESSING_FAILED = "processing_failed"
    QUEUE_FULL = "queue_full"
    RATE_LIMITED = "rate_limited"
    INSUFFICIENT_DISK = "insufficient_disk"
    RESULT_EXPIRED = "result_expired"
    INTERNAL_ERROR = "internal_error"


PUBLIC_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.INVALID_URL: "Informe uma URL HTTP ou HTTPS válida.",
    ErrorCode.BLOCKED_DESTINATION: "O destino informado não é permitido.",
    ErrorCode.UNSUPPORTED_CONTENT: "Este conteúdo não é suportado.",
    ErrorCode.UNAVAILABLE_CONTENT: "O conteúdo não está disponível.",
    ErrorCode.AUTHENTICATION_REQUIRED: "Este conteúdo exige autenticação não suportada.",
    ErrorCode.DOWNLOAD_FAILED: "Não foi possível baixar o conteúdo.",
    ErrorCode.PROCESSING_FAILED: "Falha no processamento.",
    ErrorCode.QUEUE_FULL: "Servidor ocupado. Tente novamente mais tarde.",
    ErrorCode.RATE_LIMITED: "Muitas solicitações. Tente novamente mais tarde.",
    ErrorCode.INSUFFICIENT_DISK: (
        "Servidor sem espaço disponível suficiente para iniciar este download."
    ),
    ErrorCode.RESULT_EXPIRED: "O resultado expirou.",
    ErrorCode.INTERNAL_ERROR: "Ocorreu um erro interno.",
}


@dataclass(frozen=True, slots=True)
class ClassifiedError:
    code: ErrorCode
    message: str


def public_error(code: ErrorCode) -> ClassifiedError:
    return ClassifiedError(code=code, message=PUBLIC_MESSAGES[code])


def classify_processing_exception(exc: Exception) -> ClassifiedError:
    """Classify known yt-dlp/pipeline failures without returning exception text."""

    detail = str(exc).casefold()
    if any(marker in detail for marker in ("login", "sign in", "authentication", "cookies")):
        return public_error(ErrorCode.AUTHENTICATION_REQUIRED)
    if any(marker in detail for marker in ("unsupported url", "no suitable extractor")):
        return public_error(ErrorCode.UNSUPPORTED_CONTENT)
    if any(
        marker in detail for marker in ("unavailable", "private video", "removed", "not available")
    ):
        return public_error(ErrorCode.UNAVAILABLE_CONTENT)
    if any(marker in detail for marker in ("ffmpeg", "postprocess", "processing", "merge")):
        return public_error(ErrorCode.PROCESSING_FAILED)
    return public_error(ErrorCode.DOWNLOAD_FAILED)
