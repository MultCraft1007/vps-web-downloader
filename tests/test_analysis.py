from __future__ import annotations

from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from yt_dlp.utils import DownloadError

import app.analyzer as analyzer_module
import app.api as api_module
from app.analyzer import (
    InaccessibleMediaError,
    InternalAnalysisError,
    UnsupportedURLError,
    YtDlpAnalyzer,
    normalize_analysis,
)
from app.api import get_analyzer, router
from app.security import BlockedDestinationError, DestinationResolutionError, InvalidURLError


@pytest.fixture
def fake_analyzer() -> Mock:
    return Mock(spec=YtDlpAnalyzer)


@pytest.fixture
def client(fake_analyzer: Mock) -> TestClient:
    application = FastAPI()
    application.include_router(router)
    application.dependency_overrides[get_analyzer] = lambda: fake_analyzer
    return TestClient(application)


def test_normalizes_individual_content() -> None:
    result = normalize_analysis(
        {"title": "Clip", "thumbnail": "https://img/x", "duration": 12, "uploader": "Author"}
    )
    assert result == {
        "type": "video",
        "title": "Clip",
        "thumbnail": "https://img/x",
        "duration": 12,
        "author": "Author",
    }


def test_normalizes_playlist_and_skips_invalid_entries() -> None:
    result = normalize_analysis(
        {
            "_type": "playlist",
            "title": "List",
            "entries": iter([{"title": "One", "channel": "Channel"}, None]),
        }
    )
    assert result == {
        "type": "playlist",
        "title": "List",
        "items": [{"title": "One", "thumbnail": None, "duration": None, "author": "Channel"}],
    }


def test_wrapper_uses_fixed_safe_options_and_never_downloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ydl = Mock()
    ydl.__enter__ = Mock(return_value=ydl)
    ydl.__exit__ = Mock(return_value=False)
    factory = Mock(return_value=ydl)
    ydl.extract_info.return_value = {"title": "Clip"}
    monkeypatch.setattr(analyzer_module, "YoutubeDL", factory)

    assert YtDlpAnalyzer().analyze("https://public.example/video")["type"] == "video"
    options = factory.call_args.args[0]
    assert options["skip_download"] is True
    assert options["extract_flat"] == "in_playlist"
    ydl.extract_info.assert_called_once_with("https://public.example/video", download=False)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (DownloadError("Unsupported URL: test"), UnsupportedURLError),
        (DownloadError("Private video"), InaccessibleMediaError),
        (RuntimeError("secret detail"), InternalAnalysisError),
    ],
)
def test_wrapper_converts_yt_dlp_errors(
    monkeypatch: pytest.MonkeyPatch, error: Exception, expected: type[Exception]
) -> None:
    ydl = Mock()
    ydl.__enter__ = Mock(return_value=ydl)
    ydl.__exit__ = Mock(return_value=False)
    ydl.extract_info.side_effect = error
    monkeypatch.setattr(analyzer_module, "YoutubeDL", Mock(return_value=ydl))
    with pytest.raises(expected):
        YtDlpAnalyzer().analyze("https://public.example/video")


@pytest.mark.parametrize(
    ("validation_error", "status_code", "code"),
    [
        (InvalidURLError("private detail"), 422, "invalid_url"),
        (BlockedDestinationError("private detail"), 403, "blocked_destination"),
        (DestinationResolutionError("private detail"), 422, "unresolvable_destination"),
    ],
)
def test_validation_failure_never_calls_wrapper(
    client: TestClient,
    fake_analyzer: Mock,
    monkeypatch: pytest.MonkeyPatch,
    validation_error: Exception,
    status_code: int,
    code: str,
) -> None:
    validator = Mock(side_effect=validation_error)
    monkeypatch.setattr(api_module, "validate_public_url", validator)
    response = client.post("/api/analyze", json={"url": "bad"})
    assert response.status_code == status_code
    assert response.json()["detail"]["code"] == code
    assert "private detail" not in response.text
    fake_analyzer.analyze.assert_not_called()


def test_api_returns_individual_analysis(
    client: TestClient, fake_analyzer: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api_module, "validate_public_url", lambda url: url)
    fake_analyzer.analyze.return_value = {
        "type": "video",
        "title": "Clip",
        "thumbnail": None,
        "duration": 10,
        "author": "Author",
    }
    response = client.post("/api/analyze", json={"url": "https://public.example/v"})
    assert response.status_code == 200
    assert response.json()["type"] == "video"


def test_api_returns_playlist_analysis(
    client: TestClient, fake_analyzer: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api_module, "validate_public_url", lambda url: url)
    fake_analyzer.analyze.return_value = {"type": "playlist", "title": "List", "items": []}
    response = client.post("/api/analyze", json={"url": "https://public.example/list"})
    assert response.status_code == 200
    assert response.json() == {"type": "playlist", "title": "List", "items": []}


@pytest.mark.parametrize(
    ("error", "status_code", "code"),
    [
        (UnsupportedURLError("secret extractor output"), 422, "unsupported_url"),
        (InaccessibleMediaError("secret extractor output"), 502, "inaccessible_media"),
        (InternalAnalysisError("secret extractor output"), 500, "analysis_error"),
    ],
)
def test_api_sanitizes_analysis_errors(
    client: TestClient,
    fake_analyzer: Mock,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status_code: int,
    code: str,
) -> None:
    monkeypatch.setattr(api_module, "validate_public_url", lambda url: url)
    fake_analyzer.analyze.side_effect = error
    response = client.post("/api/analyze", json={"url": "https://public.example/v"})
    assert response.status_code == status_code
    assert response.json()["detail"]["code"] == code
    assert "secret extractor output" not in response.text


def test_missing_url_is_rejected_without_analysis(client: TestClient, fake_analyzer: Mock) -> None:
    response = client.post("/api/analyze", json={})
    assert response.status_code == 422
    fake_analyzer.analyze.assert_not_called()
