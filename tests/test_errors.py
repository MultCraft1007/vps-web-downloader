import pytest
from yt_dlp.utils import DownloadError

from app.downloader import DownloadPipelineError
from app.errors import ErrorCode, classify_processing_exception, public_error


def test_known_processing_failures_are_classified_without_detail_leak() -> None:
    secret = "ffmpeg failed at C:/private/token/input.webm"
    classified = classify_processing_exception(RuntimeError(secret))

    assert classified.code is ErrorCode.PROCESSING_FAILED
    assert secret not in classified.message
    assert "private" not in classified.message


def test_authentication_failure_has_stable_public_category() -> None:
    classified = classify_processing_exception(RuntimeError("Sign in with secret cookies"))

    assert classified == public_error(ErrorCode.AUTHENTICATION_REQUIRED)


def _wrapped_download_error(detail: str) -> DownloadPipelineError:
    try:
        raise DownloadError(detail)
    except DownloadError as exc:
        try:
            raise DownloadPipelineError("media processing failed") from exc
        except DownloadPipelineError as wrapped:
            return wrapped


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        ("Sign in to confirm your age with cookies", ErrorCode.AUTHENTICATION_REQUIRED),
        ("Unsupported URL: https://unsupported.invalid/item", ErrorCode.UNSUPPORTED_CONTENT),
        ("This video is unavailable", ErrorCode.UNAVAILABLE_CONTENT),
        ("HTTP Error 503: upstream failed", ErrorCode.DOWNLOAD_FAILED),
        ("ffmpeg conversion failed at C:/secret/input.webm", ErrorCode.PROCESSING_FAILED),
    ],
)
def test_wrapped_ytdlp_failure_uses_nested_diagnostic_only_for_classification(
    detail: str,
    expected: ErrorCode,
) -> None:
    classified = classify_processing_exception(_wrapped_download_error(detail))

    assert classified == public_error(expected)
    assert detail not in classified.message


def test_implicit_exception_context_is_classified() -> None:
    try:
        raise DownloadError("Private video: login required")
    except DownloadError:
        try:
            raise DownloadPipelineError("media processing failed")
        except DownloadPipelineError as wrapped:
            classified = classify_processing_exception(wrapped)

    assert classified == public_error(ErrorCode.AUTHENTICATION_REQUIRED)


def test_exception_chain_walk_is_bounded() -> None:
    nested: Exception = RuntimeError("Sign in with cookies")
    for index in range(9):
        wrapper = RuntimeError(f"wrapper {index}")
        wrapper.__cause__ = nested
        nested = wrapper

    classified = classify_processing_exception(nested)

    assert classified == public_error(ErrorCode.DOWNLOAD_FAILED)
