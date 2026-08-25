"""Controlled yt-dlp metadata analysis and response normalization."""

from __future__ import annotations

import logging
import socket
import threading
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any, Literal, TypedDict
from urllib.parse import urlsplit

from yt_dlp import YoutubeDL  # type: ignore[import-untyped]
from yt_dlp.utils import DownloadError  # type: ignore[import-untyped]

from app.media import VideoQuality, available_video_options
from app.security import URLSecurityError, guarded_getaddrinfo

logger = logging.getLogger(__name__)


class AnalysisError(Exception):
    """Base class for errors safe for the API layer to classify."""


class UnsupportedURLError(AnalysisError):
    """The URL is not supported by any available extractor."""


class InaccessibleMediaError(AnalysisError):
    """The extractor recognized the URL but could not access its metadata."""


class InternalAnalysisError(AnalysisError):
    """An unexpected internal analysis failure occurred."""


class VideoResult(TypedDict):
    type: Literal["video"]
    id: str | None
    title: str | None
    thumbnail: str | None
    duration: int | float | None
    author: str | None
    video_options: list[VideoQuality]


class PlaylistItem(TypedDict):
    id: str | None
    title: str | None
    thumbnail: str | None
    duration: int | float | None
    author: str | None
    url: str | None


class PlaylistResult(TypedDict):
    type: Literal["playlist"]
    id: str | None
    title: str | None
    items: list[PlaylistItem]


AnalysisResult = VideoResult | PlaylistResult

_DNS_GUARD_LOCK = threading.Lock()


@contextmanager
def _guard_transport_dns() -> Iterator[None]:
    """Guard every process-level DNS lookup made during one yt-dlp analysis.

    ``socket.getaddrinfo`` is process-global, so the lock must cover both its
    replacement and the complete extraction. Every lookup delegates exactly
    once to the resolver captured before the replacement and validates the
    returned socket addresses before the caller can connect to them.
    """

    with _DNS_GUARD_LOCK:
        original_getaddrinfo = socket.getaddrinfo

        def guarded_resolver(
            host: str | bytes | None,
            port: str | bytes | int | None,
            family: int = 0,
            type: int = 0,
            proto: int = 0,
            flags: int = 0,
        ) -> Any:
            return guarded_getaddrinfo(
                host,
                port,
                family,
                type,
                proto,
                flags,
                delegate=original_getaddrinfo,
            )

        socket.getaddrinfo = guarded_resolver
        try:
            yield
        finally:
            socket.getaddrinfo = original_getaddrinfo


class _SafeYoutubeDL(YoutubeDL):  # type: ignore[misc]
    """YoutubeDL restricted to the stdlib urllib transport."""

    def build_request_director(
        self,
        handlers: Iterable[Any],
        preferences: Iterable[Any] | None = None,
    ) -> Any:
        urllib_handlers = [handler for handler in handlers if handler.RH_KEY == "Urllib"]
        return super().build_request_director(urllib_handlers, preferences)


@contextmanager
def safe_youtube_dl(options: Mapping[str, Any]) -> Iterator[YoutubeDL]:
    """Create a network-guarded yt-dlp instance from backend-owned options.

    Callers must construct ``options`` from domain choices, never request data.
    Proxy inheritance stays disabled even if a caller accidentally omits it.
    """

    controlled_options = dict(options)
    controlled_options["proxy"] = ""
    with _guard_transport_dns(), _SafeYoutubeDL(controlled_options) as ydl:
        yield ydl


def _author(info: Mapping[str, Any]) -> str | None:
    for key in ("uploader", "channel", "creator"):
        value = info.get(key)
        if isinstance(value, str):
            return value
    return None


def _thumbnail(info: Mapping[str, Any]) -> str | None:
    thumbnail = info.get("thumbnail")
    if isinstance(thumbnail, str):
        return thumbnail
    thumbnails = info.get("thumbnails")
    if isinstance(thumbnails, list):
        for candidate in reversed(thumbnails):
            if isinstance(candidate, Mapping) and isinstance(candidate.get("url"), str):
                return str(candidate["url"])
    return None


def _duration(info: Mapping[str, Any]) -> int | float | None:
    value = info.get("duration")
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def playlist_entry_url(info: Mapping[str, Any]) -> str | None:
    """Return a usable public entry URL without exposing extractor-only values."""

    for key in ("webpage_url", "original_url", "url"):
        candidate = info.get(key)
        if not isinstance(candidate, str):
            continue
        try:
            parsed = urlsplit(candidate)
            if (
                parsed.scheme.lower() in {"http", "https"}
                and parsed.hostname
                and parsed.username is None
                and parsed.password is None
            ):
                return candidate
        except ValueError:
            continue
    return None


def _playlist_item(info: Mapping[str, Any]) -> PlaylistItem:
    return {
        "id": info.get("id") if isinstance(info.get("id"), str) else None,
        "title": info.get("title") if isinstance(info.get("title"), str) else None,
        "thumbnail": _thumbnail(info),
        "duration": _duration(info),
        "author": _author(info),
        "url": playlist_entry_url(info),
    }


def _entries(value: object) -> list[Mapping[str, Any]]:
    if value is None or isinstance(value, (str, bytes, Mapping)):
        return []
    if not isinstance(value, Iterable):
        return []
    return [entry for entry in value if isinstance(entry, Mapping)]


def normalize_analysis(info: Mapping[str, Any]) -> AnalysisResult:
    """Normalize yt-dlp's extractor-specific metadata into the public shape."""

    entry_value = info.get("entries")
    is_playlist = info.get("_type") in {"playlist", "multi_video"} or entry_value is not None
    if is_playlist:
        return {
            "type": "playlist",
            "id": info.get("id") if isinstance(info.get("id"), str) else None,
            "title": info.get("title") if isinstance(info.get("title"), str) else None,
            "items": [_playlist_item(entry) for entry in _entries(entry_value)],
        }
    return {
        "type": "video",
        "id": info.get("id") if isinstance(info.get("id"), str) else None,
        "title": info.get("title") if isinstance(info.get("title"), str) else None,
        "thumbnail": _thumbnail(info),
        "duration": _duration(info),
        "author": _author(info),
        "video_options": available_video_options(info),
    }


class YtDlpAnalyzer:
    """Expose only the metadata operation needed by the application."""

    _OPTIONS: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        # Do not inherit HTTP(S)_PROXY: a remote proxy could resolve destination
        # hostnames outside the guarded socket path.
        "proxy": "",
    }

    def analyze(self, url: str) -> AnalysisResult:
        try:
            with safe_youtube_dl(self._OPTIONS) as ydl:
                info = ydl.extract_info(url, download=False)
            if not isinstance(info, Mapping):
                raise InternalAnalysisError("yt-dlp returned invalid metadata")
            return normalize_analysis(info)
        except DownloadError as exc:
            # yt-dlp exposes extractor failures through DownloadError. Its stable
            # "Unsupported URL" marker is the only detail used for classification;
            # the original message is never returned to the client.
            if "unsupported url" in str(exc).lower():
                raise UnsupportedURLError("unsupported URL") from exc
            raise InaccessibleMediaError("media is inaccessible") from exc
        except AnalysisError:
            raise
        except URLSecurityError:
            raise
        except Exception as exc:
            logger.exception("Unexpected yt-dlp analysis failure")
            raise InternalAnalysisError("internal analysis failure") from exc
