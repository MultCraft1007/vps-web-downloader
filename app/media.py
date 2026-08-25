"""Public media choices and their controlled yt-dlp translations."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any


class VideoQuality(StrEnum):
    """Video quality limits accepted from API clients."""

    BEST = "best"
    P1080 = "1080"
    P720 = "720"
    P480 = "480"
    P360 = "360"


class AudioFormat(StrEnum):
    """Audio output formats accepted from API clients."""

    MP3 = "mp3"
    M4A = "m4a"
    OPUS = "opus"
    BEST = "best"


_VIDEO_CAPS: tuple[VideoQuality, ...] = (
    VideoQuality.P1080,
    VideoQuality.P720,
    VideoQuality.P480,
    VideoQuality.P360,
)


def parse_video_quality(value: str) -> VideoQuality:
    """Parse one public quality token, rejecting yt-dlp expressions."""

    try:
        return VideoQuality(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid video quality") from exc


def parse_audio_format(value: str) -> AudioFormat:
    """Parse one public audio token, rejecting arbitrary codec/options input."""

    try:
        return AudioFormat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid audio format") from exc


def video_format_selector(quality: VideoQuality | str) -> str:
    """Translate a public quality into a fixed video+audio selector.

    The first branch handles sites exposing separate streams. The fallback
    handles a combined stream, while preserving the requested height ceiling.
    """

    parsed = parse_video_quality(quality) if isinstance(quality, str) else quality
    if parsed is VideoQuality.BEST:
        return "bestvideo+bestaudio/best"
    height = int(parsed.value)
    return f"bestvideo[height<={height}]+bestaudio/best[height<={height}]"


def audio_download_options(audio_format: AudioFormat | str) -> dict[str, Any]:
    """Return controlled yt-dlp options using the best available audio source."""

    parsed = parse_audio_format(audio_format) if isinstance(audio_format, str) else audio_format
    options: dict[str, Any] = {"format": "bestaudio/best"}
    if parsed is AudioFormat.BEST:
        return options
    options["postprocessors"] = [
        {
            "key": "FFmpegExtractAudio",
            "preferredcodec": parsed.value,
        }
    ]
    return options


def _video_heights(info: Mapping[str, Any]) -> set[int]:
    heights: set[int] = set()
    formats = info.get("formats")
    if not isinstance(formats, list):
        formats = []
    for media_format in formats:
        if not isinstance(media_format, Mapping):
            continue
        height = media_format.get("height")
        vcodec = media_format.get("vcodec")
        if (
            isinstance(height, (int, float))
            and not isinstance(height, bool)
            and height > 0
            and vcodec != "none"
        ):
            heights.add(int(height))

    height = info.get("height")
    if isinstance(height, (int, float)) and not isinstance(height, bool) and height > 0:
        heights.add(int(height))
    return heights


def available_video_options(info: Mapping[str, Any]) -> list[VideoQuality]:
    """Derive useful public quality ceilings without exposing format IDs.

    ``best`` is always available. A numeric ceiling is offered only when it is
    not above the source maximum and at least one source stream fits under it.
    An exact-height stream is intentionally not required.
    """

    heights = _video_heights(info)
    if not heights:
        return [VideoQuality.BEST]
    maximum = max(heights)
    return [VideoQuality.BEST] + [
        cap
        for cap in _VIDEO_CAPS
        if int(cap.value) <= maximum and any(height <= int(cap.value) for height in heights)
    ]
