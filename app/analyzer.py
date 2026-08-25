"""Controlled yt-dlp metadata analysis and response normalization."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from typing import Any, Literal, TypedDict

from yt_dlp import YoutubeDL  # type: ignore[import-untyped]
from yt_dlp.utils import DownloadError  # type: ignore[import-untyped]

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
    title: str | None
    thumbnail: str | None
    duration: int | float | None
    author: str | None


class PlaylistItem(TypedDict):
    title: str | None
    thumbnail: str | None
    duration: int | float | None
    author: str | None


class PlaylistResult(TypedDict):
    type: Literal["playlist"]
    title: str | None
    items: list[PlaylistItem]


AnalysisResult = VideoResult | PlaylistResult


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


def _playlist_item(info: Mapping[str, Any]) -> PlaylistItem:
    return {
        "title": info.get("title") if isinstance(info.get("title"), str) else None,
        "thumbnail": _thumbnail(info),
        "duration": _duration(info),
        "author": _author(info),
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
            "title": info.get("title") if isinstance(info.get("title"), str) else None,
            "items": [_playlist_item(entry) for entry in _entries(entry_value)],
        }
    return {
        "type": "video",
        "title": info.get("title") if isinstance(info.get("title"), str) else None,
        "thumbnail": _thumbnail(info),
        "duration": _duration(info),
        "author": _author(info),
    }


class YtDlpAnalyzer:
    """Expose only the metadata operation needed by the application."""

    _OPTIONS: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
    }

    def analyze(self, url: str) -> AnalysisResult:
        try:
            with YoutubeDL(dict(self._OPTIONS)) as ydl:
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
        except Exception as exc:
            logger.exception("Unexpected yt-dlp analysis failure")
            raise InternalAnalysisError("internal analysis failure") from exc
