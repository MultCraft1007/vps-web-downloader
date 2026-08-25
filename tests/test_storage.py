from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from app.storage import JobStorage, StoragePathError


def test_storage_creates_canonical_isolated_job_directory(tmp_path: Path) -> None:
    storage = JobStorage(tmp_path / "data")
    job_id = str(uuid4())

    directory = storage.create(job_id)

    assert directory == (tmp_path / "data" / "jobs" / job_id).resolve()
    assert directory.is_dir()
    assert storage.resolve(job_id, "nested/result.mp4") == directory / "nested" / "result.mp4"


@pytest.mark.parametrize(
    "path",
    [
        "../escape",
        "nested/../../escape",
        "./result.mp4",
        "nested//result.mp4",
        r"nested\..\escape",
        r"C:\external\result.mp4",
        "/external/result.mp4",
    ],
)
def test_storage_rejects_traversal_and_absolute_paths(tmp_path: Path, path: str) -> None:
    storage = JobStorage(tmp_path)
    job_id = str(uuid4())
    storage.create(job_id)

    with pytest.raises(StoragePathError):
        storage.resolve(job_id, path)


@pytest.mark.parametrize("job_id", ["../jobs", "not-a-uuid", "{uuid}"])
def test_storage_rejects_noncanonical_job_ids(tmp_path: Path, job_id: str) -> None:
    with pytest.raises(StoragePathError):
        JobStorage(tmp_path).create(job_id)


def test_membership_and_result_require_an_existing_internal_file(tmp_path: Path) -> None:
    storage = JobStorage(tmp_path / "data")
    job_id = str(uuid4())
    directory = storage.create(job_id)
    result = directory / "result.mp4"
    result.write_bytes(b"media")
    external = tmp_path / "external.mp4"
    external.write_bytes(b"secret")

    assert storage.contains(job_id, result) is True
    assert storage.contains(job_id, "result.mp4") is True
    assert storage.contains(job_id, external) is False
    assert storage.result(job_id, result) == result
    assert storage.result(job_id, external) is None
    assert storage.result(job_id, directory / "missing.mp4") is None


def test_remove_is_scoped_and_idempotent(tmp_path: Path) -> None:
    storage = JobStorage(tmp_path / "data")
    first = str(uuid4())
    second = str(uuid4())
    storage.create(first).joinpath("one.part").write_bytes(b"one")
    second_dir = storage.create(second)

    assert storage.remove(first) is True
    assert storage.remove(first) is False
    assert second_dir.is_dir()
