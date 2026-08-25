from __future__ import annotations

import pytest

from app.filenames import sanitize_filename


@pytest.mark.parametrize(
    ("unsafe", "expected"),
    [
        ("folder/video.mp4", "folder_video.mp4"),
        (r"folder\video.mp4", "folder_video.mp4"),
        ("../..", "download"),
        ("..", "download"),
        ("\r\nContent-Disposition: attachment.mp4", "Content-Disposition_ attachment.mp4"),
        ("movie\x00name.mp4", "movie_name.mp4"),
        ("   ", "download"),
        ("CON.txt", "_CON.txt"),
    ],
)
def test_sanitize_filename_blocks_unsafe_segments_and_header_controls(
    unsafe: str, expected: str
) -> None:
    assert sanitize_filename(unsafe) == expected


def test_sanitize_filename_preserves_readable_unicode_and_extension() -> None:
    assert sanitize_filename("  Vídeo de verão 🎬.mp4  ") == "Vídeo de verão 🎬.mp4"


def test_sanitize_filename_has_utf8_byte_limit_and_preserves_extension() -> None:
    result = sanitize_filename(f"{'á' * 200}.webm", max_bytes=80)

    assert len(result.encode("utf-8")) <= 80
    assert result.endswith(".webm")


def test_sanitize_filename_uses_safe_fallback() -> None:
    assert sanitize_filename(None, fallback="../my\r\nfile") == "my_file"


def test_sanitize_filename_rejects_unusable_limit() -> None:
    with pytest.raises(ValueError, match="at least 16"):
        sanitize_filename("movie.mp4", max_bytes=10)
