"""HTTP API for metadata analysis."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.analyzer import (
    AnalysisResult,
    InaccessibleMediaError,
    InternalAnalysisError,
    UnsupportedURLError,
    YtDlpAnalyzer,
)
from app.security import (
    BlockedDestinationError,
    DestinationResolutionError,
    InvalidURLError,
    validate_public_url,
)

router = APIRouter(prefix="/api", tags=["analysis"])


class AnalyzeRequest(BaseModel):
    url: str


def get_analyzer() -> YtDlpAnalyzer:
    return YtDlpAnalyzer()


def _public_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


@router.post("/analyze", response_model=None)
async def analyze_url(
    payload: AnalyzeRequest,
    analyzer: Annotated[YtDlpAnalyzer, Depends(get_analyzer)],
) -> AnalysisResult:
    try:
        safe_url = validate_public_url(payload.url)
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
        raise _public_error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "unsupported_url",
            "A URL não é suportada.",
        ) from exc
    except InaccessibleMediaError as exc:
        raise _public_error(
            status.HTTP_502_BAD_GATEWAY,
            "inaccessible_media",
            "Não foi possível acessar o conteúdo.",
        ) from exc
    except InternalAnalysisError as exc:
        raise _public_error(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "analysis_error",
            "Não foi possível analisar a URL.",
        ) from exc
