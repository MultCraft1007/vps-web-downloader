from __future__ import annotations

import pytest

from app.media import (
    AudioFormat,
    VideoQuality,
    audio_download_options,
    available_video_options,
    parse_audio_format,
    parse_video_quality,
    video_format_selector,
)


def test_best_video_selector_supports_separate_and_combined_streams() -> None:
    assert video_format_selector(VideoQuality.BEST) == "bestvideo+bestaudio/best"


@pytest.mark.parametrize(
    ("quality", "expected"),
    [
        ("1080", "bestvideo[height<=1080]+bestaudio/best[height<=1080]"),
        ("720", "bestvideo[height<=720]+bestaudio/best[height<=720]"),
    ],
)
def test_bounded_video_selector_supports_separate_and_combined_streams(
    quality: str, expected: str
) -> None:
    assert video_format_selector(quality) == expected


def test_available_options_do_not_require_an_exact_resolution() -> None:
    info = {
        "formats": [
            {"height": 1440, "vcodec": "av01", "format_id": "not-public"},
            {"height": 720, "vcodec": "avc1"},
            {"height": 480, "vcodec": "avc1"},
        ]
    }
    assert available_video_options(info) == ["best", "1080", "720", "480"]


def test_available_options_do_not_offer_caps_above_source_maximum() -> None:
    info = {
        "formats": [
            {"height": 720, "vcodec": "avc1"},
            {"height": 360, "vcodec": "avc1"},
            {"height": None, "vcodec": "none"},
        ]
    }
    assert available_video_options(info) == ["best", "720", "480", "360"]


def test_available_options_ignore_audio_only_formats_and_hide_format_ids() -> None:
    info = {"formats": [{"format_id": "audio-secret", "height": 1080, "vcodec": "none"}]}
    assert available_video_options(info) == ["best"]


@pytest.mark.parametrize("quality", ["2160", "720p", "", "bestvideo+bestaudio"])
def test_invalid_video_quality_is_rejected(quality: str) -> None:
    with pytest.raises(ValueError, match="invalid video quality"):
        parse_video_quality(quality)


@pytest.mark.parametrize("audio_format", [AudioFormat.MP3, AudioFormat.M4A, AudioFormat.OPUS])
def test_converted_audio_uses_best_source_and_controlled_postprocessor(
    audio_format: AudioFormat,
) -> None:
    options = audio_download_options(audio_format)
    assert options == {
        "format": "bestaudio/best",
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": audio_format.value}],
    }


def test_best_audio_avoids_conversion() -> None:
    assert audio_download_options("best") == {"format": "bestaudio/best"}


@pytest.mark.parametrize("audio_format", ["wav", "aac", "", "mp3 --exec calc"])
def test_invalid_audio_format_is_rejected(audio_format: str) -> None:
    with pytest.raises(ValueError, match="invalid audio format"):
        parse_audio_format(audio_format)
