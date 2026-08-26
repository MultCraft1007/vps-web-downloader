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
