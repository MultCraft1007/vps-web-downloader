"""Portable, readable result-filename sanitization."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

_INVALID = re.compile(r'[<>:"/\\|?*]')
_WHITESPACE = re.compile(r"\s+")
_UNDERSCORES = re.compile(r"_+")
_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


def _without_controls(value: str) -> str:
    return "".join("_" if unicodedata.category(char).startswith("C") else char for char in value)


def _truncate_utf8(value: str, maximum: int) -> str:
    encoded = value.encode("utf-8")
    if len(encoded) <= maximum:
        return value
    return encoded[:maximum].decode("utf-8", errors="ignore")


def sanitize_filename(
    value: str | None,
    *,
    fallback: str = "download",
    max_bytes: int = 180,
) -> str:
    """Return a single safe filename suitable for disk and HTTP headers.

    The byte limit is intentional: it remains stable for multibyte Unicode and
    leaves room for the surrounding job-directory path on common filesystems.
    """

    if max_bytes < 16:
        raise ValueError("max_bytes must be at least 16")
    candidate = unicodedata.normalize("NFC", value or "")
    candidate = _without_controls(candidate)
    candidate = _INVALID.sub("_", candidate)
    candidate = _WHITESPACE.sub(" ", candidate)
    candidate = _UNDERSCORES.sub("_", candidate).strip(" ._")
    if not candidate or candidate in {".", ".."}:
        candidate = fallback
    candidate = unicodedata.normalize("NFC", _without_controls(candidate))
    candidate = _INVALID.sub("_", candidate)
    candidate = _WHITESPACE.sub(" ", candidate).strip(" ._") or "download"
    candidate = _UNDERSCORES.sub("_", candidate)

    suffix = Path(candidate).suffix
    stem = candidate[: -len(suffix)] if suffix else candidate
    if stem.upper() in _WINDOWS_RESERVED:
        stem = f"_{stem}"
    suffix_budget = min(len(suffix.encode("utf-8")), max_bytes // 3)
    suffix = _truncate_utf8(suffix, suffix_budget) if suffix_budget else ""
    stem = _truncate_utf8(stem, max_bytes - len(suffix.encode("utf-8"))).rstrip(" ._")
    candidate = f"{stem or 'download'}{suffix}"
    return _truncate_utf8(candidate, max_bytes).rstrip(" .") or "download"
