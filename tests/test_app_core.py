from __future__ import annotations

from pathlib import Path

import pytest
from app.main import app
from fastapi.testclient import TestClient

from app.config import Settings


def test_settings_use_configurable_data_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VWD_DATA_DIR", str(tmp_path / "custom"))
    monkeypatch.setenv("VWD_DATABASE_PATH", "state.sqlite3")

    settings = Settings.from_env()

    assert settings.data_dir == (tmp_path / "custom").resolve()
    assert settings.database_path == (tmp_path / "custom" / "state.sqlite3").resolve()


def test_application_starts_and_health_check_succeeds() -> None:
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_home_page_can_be_opened() -> None:
    with TestClient(app) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert "VPS Web Downloader" in response.text
