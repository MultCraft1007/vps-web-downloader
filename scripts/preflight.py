"""Validate the local runtime before starting VPS Web Downloader."""

from __future__ import annotations

import importlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

MINIMUM_PYTHON = (3, 11)


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    ok: bool
    detail: str


def _ffmpeg_program(name: str, configured_location: str | None) -> str | None:
    """Resolve an ffmpeg-family program using yt-dlp-compatible location semantics."""

    executable_name = f"{name}.exe" if os.name == "nt" else name
    if configured_location and configured_location.strip():
        configured = Path(configured_location).expanduser()
        if configured.is_dir():
            candidate = configured / executable_name
        elif configured.name.lower() in {"ffmpeg", "ffmpeg.exe", "ffprobe", "ffprobe.exe"}:
            candidate = configured.with_name(executable_name)
        else:
            candidate = configured / executable_name
        if candidate.is_file():
            return str(candidate)
        return None
    return shutil.which(name)


def _program_works(program: str) -> bool:
    try:
        completed = subprocess.run(
            [program, "-version"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


def check_python() -> CheckResult:
    minimum = ".".join(map(str, MINIMUM_PYTHON))
    current = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    return CheckResult(
        "python", sys.version_info >= MINIMUM_PYTHON, f"{current} (minimum {minimum})"
    )


def check_yt_dlp() -> CheckResult:
    try:
        module = importlib.import_module("yt_dlp")
    except ImportError:
        return CheckResult("yt-dlp", False, "Python package is not importable")
    version_module = getattr(module, "version", None)
    version = getattr(version_module, "__version__", "installed")
    return CheckResult("yt-dlp", True, str(version))


def check_media_program(name: str) -> CheckResult:
    program = _ffmpeg_program(name, os.getenv("VWD_FFMPEG_LOCATION"))
    if program is None:
        return CheckResult(name, False, "not found in VWD_FFMPEG_LOCATION or PATH")
    if not _program_works(program):
        return CheckResult(name, False, "found but could not execute successfully")
    return CheckResult(name, True, "available")


def check_data_dir() -> CheckResult:
    data_dir = Path(os.getenv("VWD_DATA_DIR", "data")).expanduser().resolve()
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(prefix=".vwd-write-check-", dir=data_dir, delete=True):
            pass
    except OSError as exc:
        return CheckResult("data-dir", False, f"not writable ({exc.__class__.__name__})")
    return CheckResult("data-dir", True, "writable")


def check_sqlite() -> CheckResult:
    data_dir = Path(os.getenv("VWD_DATA_DIR", "data")).expanduser().resolve()
    configured = Path(os.getenv("VWD_DATABASE_PATH", "downloads.sqlite3")).expanduser()
    database_path = configured if configured.is_absolute() else data_dir / configured
    try:
        database_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(database_path, timeout=10) as connection:
            result = connection.execute("PRAGMA quick_check").fetchone()
    except (OSError, sqlite3.Error) as exc:
        return CheckResult("sqlite", False, f"initialization failed ({exc.__class__.__name__})")
    ok = result is not None and result[0] == "ok"
    return CheckResult("sqlite", ok, "initialized" if ok else "integrity check failed")


def run_checks() -> list[CheckResult]:
    return [
        check_python(),
        check_yt_dlp(),
        check_media_program("ffmpeg"),
        check_media_program("ffprobe"),
        check_data_dir(),
        check_sqlite(),
    ]


def main() -> int:
    results = run_checks()
    for result in results:
        marker = "PASS" if result.ok else "FAIL"
        print(f"[{marker}] {result.name}: {result.detail}")
    return 0 if all(result.ok for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
