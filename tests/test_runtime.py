from __future__ import annotations

import importlib.util
import os
import stat
import sys
from pathlib import Path
from types import ModuleType

from pytest import MonkeyPatch

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load_preflight() -> ModuleType:
    script = PROJECT_ROOT / "scripts" / "preflight.py"
    spec = importlib.util.spec_from_file_location("vwd_preflight", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _fake_program(directory: Path, name: str) -> Path:
    suffix = ".exe" if os.name == "nt" else ""
    program = directory / f"{name}{suffix}"
    program.write_bytes(b"fake")
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    return program


def test_preflight_resolves_ffmpeg_directory_and_sibling_binary(tmp_path: Path) -> None:
    preflight = _load_preflight()
    ffmpeg = _fake_program(tmp_path, "ffmpeg")
    ffprobe = _fake_program(tmp_path, "ffprobe")

    assert preflight._ffmpeg_program("ffmpeg", str(tmp_path)) == str(ffmpeg)
    assert preflight._ffmpeg_program("ffprobe", str(ffmpeg)) == str(ffprobe)


def test_preflight_checks_writable_data_and_sqlite(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    preflight = _load_preflight()
    monkeypatch.setenv("VWD_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("VWD_DATABASE_PATH", "runtime.sqlite3")

    assert preflight.check_data_dir().ok is True
    assert preflight.check_sqlite().ok is True
    assert (tmp_path / "runtime.sqlite3").is_file()


def test_systemd_unit_uses_loopback_preflight_restart_and_persistent_data() -> None:
    unit = (PROJECT_ROOT / "deploy/systemd/vps-web-downloader.service").read_text()

    assert "--host 127.0.0.1" in unit
    assert "--no-proxy-headers" in unit
    assert "--forwarded-allow-ips" not in unit
    assert "ExecStartPre=" in unit and "scripts/preflight.py" in unit
    assert "Restart=on-failure" in unit
    assert "StandardOutput=journal" in unit
    assert "StateDirectory=vps-web-downloader" in unit
    assert "ReadWritePaths=/var/lib/vps-web-downloader" in unit
    assert "--workers" not in unit


def test_deployment_examples_do_not_contain_credentials_or_public_origin_bind() -> None:
    tunnel = (PROJECT_ROOT / "deploy/cloudflare/config.yml.example").read_text()
    environment = (PROJECT_ROOT / "deploy/systemd/vps-web-downloader.env.example").read_text()

    assert "<TUNNEL-UUID>" in tunnel
    assert "service: http://127.0.0.1:8000" in tunnel
    assert "0.0.0.0" not in tunnel
    assert "token:" not in tunnel.lower()
    assert "VWD_DATA_DIR=/var/lib/vps-web-downloader" in environment
    assert "VWD_FFMPEG_LOCATION=/usr/bin" in environment
    assert "VWD_MAX_QUEUE_SIZE=10" in environment
    assert "VWD_MIN_FREE_DISK_GB=1.0" in environment
    assert "VWD_TRUST_PROXY_HEADERS=true" in environment
    assert "VWD_TRUSTED_PROXY_HOSTS=127.0.0.1,::1" in environment
