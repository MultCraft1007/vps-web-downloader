"""Local capacity guardrails for the single-process MVP."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class InsufficientDiskError(RuntimeError):
    """Raised before processing when the configured free-space floor is not met."""


class QueueCapacityError(RuntimeError):
    """Raised when an atomic queue-capacity check rejects a new job."""


class DiskUsage(Protocol):
    @property
    def free(self) -> int: ...


def _disk_usage(path: Path) -> DiskUsage:
    return shutil.disk_usage(path)


@dataclass(frozen=True, slots=True)
class DiskSpaceGuard:
    data_dir: Path
    minimum_free_bytes: int
    disk_usage: Callable[[Path], DiskUsage] = _disk_usage

    @classmethod
    def from_gigabytes(
        cls,
        data_dir: Path,
        minimum_free_gb: float,
        *,
        disk_usage: Callable[[Path], DiskUsage] = _disk_usage,
    ) -> DiskSpaceGuard:
        return cls(data_dir, int(minimum_free_gb * 1024**3), disk_usage)

    def ensure_available(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.disk_usage(self.data_dir).free < self.minimum_free_bytes:
            raise InsufficientDiskError("configured free-space floor was not met")
