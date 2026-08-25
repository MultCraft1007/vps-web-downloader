from __future__ import annotations

import socket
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
    safe_youtube_dl,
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
        {
            "id": "clip-1",
            "title": "Clip",
            "thumbnail": "https://img/x",
            "duration": 12,
            "uploader": "Author",
            "formats": [
                {"format_id": "hidden", "height": 1080, "vcodec": "avc1"},
                {"format_id": "also-hidden", "height": 720, "vcodec": "avc1"},
            ],
        }
    )
    assert result == {
        "type": "video",
        "id": "clip-1",
        "title": "Clip",
        "thumbnail": "https://img/x",
        "duration": 12,
        "author": "Author",
        "video_options": ["best", "1080", "720"],
    }


def test_normalizes_partial_individual_content() -> None:
    result = normalize_analysis({"id": "clip-2", "title": "Partial"})
    assert result == {
        "type": "video",
        "id": "clip-2",
        "title": "Partial",
        "thumbnail": None,
        "duration": None,
        "author": None,
        "video_options": ["best"],
    }


def test_normalizes_playlist_and_skips_invalid_entries() -> None:
    result = normalize_analysis(
        {
            "_type": "playlist",
            "id": "playlist-1",
            "title": "List",
            "entries": iter(
                [
                    {
                        "id": "entry-1",
                        "title": "One",
                        "channel": "Channel",
                        "webpage_url": "https://public.example/watch/entry-1",
                    },
                    None,
                ]
            ),
        }
    )
    assert result == {
        "type": "playlist",
        "id": "playlist-1",
        "title": "List",
        "items": [
            {
                "id": "entry-1",
                "title": "One",
                "thumbnail": None,
                "duration": None,
                "author": "Channel",
                "url": "https://public.example/watch/entry-1",
            }
        ],
    }


def test_normalizes_minimal_playlist_without_raw_extractor_data() -> None:
    result = normalize_analysis(
        {
            "_type": "playlist",
            "id": "list-id",
            "entries": [{"id": "item-id", "url": "secret extractor URL", "format_id": "42"}],
        }
    )
    assert result == {
        "type": "playlist",
        "id": "list-id",
        "title": None,
        "items": [
            {
                "id": "item-id",
                "title": None,
                "thumbnail": None,
                "duration": None,
                "author": None,
                "url": None,
            }
        ],
    }


def test_wrapper_uses_fixed_safe_options_and_never_downloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ydl = Mock()
    ydl.__enter__ = Mock(return_value=ydl)
    ydl.__exit__ = Mock(return_value=False)
    factory = Mock(return_value=ydl)
    ydl.extract_info.return_value = {"title": "Clip"}
    monkeypatch.setattr(analyzer_module, "_SafeYoutubeDL", factory)

    assert YtDlpAnalyzer().analyze("https://public.example/video")["type"] == "video"
    options = factory.call_args.args[0]
    assert options["skip_download"] is True
    assert options["extract_flat"] == "in_playlist"
    assert options["proxy"] == ""
    ydl.extract_info.assert_called_once_with("https://public.example/video", download=False)


def test_safe_youtube_dl_cannot_inherit_or_enable_a_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ydl = Mock()
    ydl.__enter__ = Mock(return_value=ydl)
    ydl.__exit__ = Mock(return_value=False)
    factory = Mock(return_value=ydl)
    monkeypatch.setattr(analyzer_module, "_SafeYoutubeDL", factory)

    with safe_youtube_dl({"proxy": "http://untrusted-proxy.invalid"}) as guarded:
        assert guarded is ydl

    assert factory.call_args.args[0]["proxy"] == ""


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
    monkeypatch.setattr(analyzer_module, "_SafeYoutubeDL", Mock(return_value=ydl))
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


def _address(ip: str) -> list[tuple[int, int, int, str, tuple[str, int]]]:
    return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 443))]


def test_transport_blocks_private_redirect_before_followup_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolutions = iter([_address("93.184.216.34"), _address("127.0.0.1")])
    original_resolver = Mock(side_effect=lambda *args: next(resolutions))
    monkeypatch.setattr(analyzer_module.socket, "getaddrinfo", original_resolver)
    reached_after_redirect = Mock()

    ydl = Mock()
    ydl.__enter__ = Mock(return_value=ydl)
    ydl.__exit__ = Mock(return_value=False)

    def extract_info(url: str, *, download: bool) -> dict[str, str]:
        socket.getaddrinfo("public.example", 443)
        socket.getaddrinfo("redirect.example", 443)
        reached_after_redirect()
        return {"title": "must not be returned"}

    ydl.extract_info.side_effect = extract_info
    monkeypatch.setattr(analyzer_module, "_SafeYoutubeDL", Mock(return_value=ydl))

    with pytest.raises(BlockedDestinationError):
        YtDlpAnalyzer().analyze("https://public.example/video")
    assert original_resolver.call_count == 2
    reached_after_redirect.assert_not_called()


def test_api_blocks_dns_rebinding_between_validation_and_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application = FastAPI()
    application.include_router(router)
    transport_client = TestClient(application)
    monkeypatch.setattr(api_module, "validate_public_url", lambda url: url)
    monkeypatch.setattr(
        analyzer_module.socket,
        "getaddrinfo",
        Mock(return_value=_address("10.0.0.7")),
    )

    ydl = Mock()
    ydl.__enter__ = Mock(return_value=ydl)
    ydl.__exit__ = Mock(return_value=False)
    ydl.extract_info.side_effect = lambda url, download: socket.getaddrinfo(
        "public-at-validation.example", 443
    )
    monkeypatch.setattr(analyzer_module, "_SafeYoutubeDL", Mock(return_value=ydl))

    response = transport_client.post(
        "/api/analyze", json={"url": "https://public-at-validation.example/video"}
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "blocked_destination"


def test_transport_restores_getaddrinfo_after_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    original_resolver = Mock(return_value=_address("93.184.216.34"))
    monkeypatch.setattr(analyzer_module.socket, "getaddrinfo", original_resolver)
    ydl = Mock()
    ydl.__enter__ = Mock(return_value=ydl)
    ydl.__exit__ = Mock(return_value=False)
    ydl.extract_info.side_effect = RuntimeError("failure")
    monkeypatch.setattr(analyzer_module, "_SafeYoutubeDL", Mock(return_value=ydl))

    with pytest.raises(InternalAnalysisError):
        YtDlpAnalyzer().analyze("https://public.example/video")
    assert analyzer_module.socket.getaddrinfo is original_resolver


def test_safe_youtube_dl_selects_only_urllib_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_build_request_director(
        instance: object, handlers: list[type[object]], preferences: object = None
    ) -> str:
        captured["handlers"] = handlers
        captured["preferences"] = preferences
        return "director"

    monkeypatch.setattr(
        analyzer_module.YoutubeDL,
        "build_request_director",
        fake_build_request_director,
    )
    urllib_handler = type("UrllibHandler", (), {"RH_KEY": "Urllib"})
    curl_handler = type("CurlHandler", (), {"RH_KEY": "CurlCFFI"})
    safe_ydl = object.__new__(analyzer_module._SafeYoutubeDL)

    result = safe_ydl.build_request_director([curl_handler, urllib_handler], ["preference"])

    assert result == "director"
    assert captured == {"handlers": [urllib_handler], "preferences": ["preference"]}
