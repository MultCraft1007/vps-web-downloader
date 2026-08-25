"""Centralized, job-isolated filesystem storage."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path, PurePosixPath, PureWindowsPath
from uuid import UUID


class StoragePathError(ValueError):
    """Raised when a requested path is outside the assigned job directory."""


class JobStorage:
    """Own files below ``DATA_DIR/jobs/{canonical UUID}`` only."""

    def __init__(self, data_dir: Path | str) -> None:
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.jobs_root = self.data_dir / "jobs"

    @staticmethod
    def validate_job_id(job_id: str) -> str:
        try:
            parsed = UUID(job_id)
        except (AttributeError, TypeError, ValueError) as exc:
            raise StoragePathError("job id must be a UUID") from exc
        canonical = str(parsed)
        if canonical != job_id:
            raise StoragePathError("job id must use canonical UUID form")
        return canonical

    def job_dir(self, job_id: str) -> Path:
        canonical = self.validate_job_id(job_id)
        return self.jobs_root / canonical

    def _check_root(self, *, create: bool = False) -> None:
        if create:
            self.jobs_root.mkdir(parents=True, exist_ok=True)
        if self.jobs_root.is_symlink() or (
            self.jobs_root.exists() and self.jobs_root.resolve() != self.jobs_root
        ):
            raise StoragePathError("jobs root escaped the configured data directory")

    def _checked_job_dir(self, job_id: str) -> Path:
        self._check_root()
        directory = self.job_dir(job_id)
        if directory.is_symlink() or (directory.exists() and directory.resolve() != directory):
            raise StoragePathError("job directory escaped storage root")
        return directory

    def create(self, job_id: str) -> Path:
        self._check_root(create=True)
        directory = self._checked_job_dir(job_id)
        if directory.is_symlink():
            raise StoragePathError("job directory cannot be a symbolic link")
        directory.mkdir(mode=0o700, exist_ok=True)
        if directory.resolve() != directory:
            raise StoragePathError("job directory escaped storage root")
        return directory

    @staticmethod
    def _validate_relative(relative: Path | str) -> None:
        raw = str(relative)
        windows = PureWindowsPath(raw)
        posix = PurePosixPath(raw)
        if not raw or windows.is_absolute() or posix.is_absolute() or windows.drive:
            raise StoragePathError("path must be relative to the job directory")
        normalized_parts = raw.replace("\\", "/").split("/")
        if any(part in {"", ".", ".."} for part in normalized_parts):
            raise StoragePathError("dot and empty path segments are not permitted")

    def resolve(self, job_id: str, relative: Path | str) -> Path:
        self._validate_relative(relative)
        directory = self._checked_job_dir(job_id).resolve()
        candidate = (directory / Path(str(relative).replace("\\", "/"))).resolve()
        if not candidate.is_relative_to(directory):
            raise StoragePathError("path escaped the job directory")
        return candidate

    def contains(self, job_id: str, candidate: Path | str) -> bool:
        try:
            directory = self._checked_job_dir(job_id).resolve()
        except StoragePathError:
            return False
        path = Path(candidate)
        if not path.is_absolute():
            try:
                path = self.resolve(job_id, path)
            except StoragePathError:
                return False
        else:
            path = path.resolve()
        return path != directory and path.is_relative_to(directory)

    def remove(self, job_id: str) -> bool:
        """Remove only the canonical job entry, without following directory symlinks."""

        self._check_root()
        directory = self.job_dir(job_id)
        if directory.is_symlink():
            directory.unlink()
            return True
        if not directory.exists():
            return False
        if not directory.is_dir():
            raise StoragePathError("job storage entry is not a directory")
        shutil.rmtree(directory)
        return True

    def result(self, job_id: str, candidate: Path | str | None) -> Path | None:
        """Return an existing regular result file only when it belongs to the job."""

        if candidate is None or not self.contains(job_id, candidate):
            return None
        result = Path(candidate)
        result = self.resolve(job_id, result) if not result.is_absolute() else result.resolve()
        return result if result.is_file() else None

    def iter_job_dirs(self) -> Iterator[tuple[str, Path]]:
        if not self.jobs_root.is_dir():
            return
        self._check_root()
        for candidate in self.jobs_root.iterdir():
            try:
                job_id = self.validate_job_id(candidate.name)
            except StoragePathError:
                continue
            if candidate.is_dir() and not candidate.is_symlink():
                yield job_id, candidate
