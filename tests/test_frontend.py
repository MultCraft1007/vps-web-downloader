from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app

STATIC_DIR = Path(__file__).parents[1] / "app" / "static"


def test_home_loads_separate_frontend_assets() -> None:
    with TestClient(create_app()) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert 'href="/static/styles.css"' in response.text
    assert 'src="/static/app.js"' in response.text
    assert "<style" not in response.text


def test_frontend_uses_safe_dom_rendering_for_remote_metadata() -> None:
    source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert ".textContent" in source
    assert "innerHTML" not in source
    assert "insertAdjacentHTML" not in source
    assert "document.write" not in source


def test_frontend_covers_analysis_jobs_polling_and_recovery_contracts() -> None:
    source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert 'analyze: "/api/analyze"' in source
    assert 'jobs: "/api/jobs"' in source
    assert "media_type: choice.mediaType" in source
    assert "payload.is_playlist = true" in source
    assert "item.url" in source
    assert "localStorage.setItem(STORAGE_KEY, job.job_id)" in source
    assert "POLL_INTERVAL_MS = 1500" in source
    assert 'new Set(["ready", "error", "expired"])' in source
    assert "download_available === true" in source
    assert "encodeURIComponent(jobId)}/download" in source
    assert 'sites: "/api/sites"' in source


def test_frontend_consumes_playlist_status_contract_without_legacy_names() -> None:
    source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "job.playlist_total" in source
    assert "job.playlist_completed" in source
    assert "job.playlist_failed" in source
    assert 'typeof job.playlist_failure_summary === "string"' in source
    assert "ui.jobSummary.textContent" in source
    assert "job.total_items" not in source
    assert "job.completed_items" not in source
    assert "job.failed_items" not in source


def test_frontend_only_offers_public_domain_choices() -> None:
    source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    for public_choice in ("best", "1080", "720", "480", "360", "mp3", "m4a", "opus"):
        assert public_choice in source
    for forbidden_option in ("--exec", "--output", "format_id", "bestvideo["):
        assert forbidden_option not in source


def test_frontend_has_accessibility_and_responsive_baseline() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert 'lang="pt-BR"' in html
    assert 'aria-live="polite"' in html
    assert 'role="progressbar"' in html
    assert 'for="sites-search"' in html
    assert 'aria-label="Sites reconhecidos pelo yt-dlp"' in html
    assert 'role", "group"' in source
    assert "aria-pressed" in source
    assert 'document.removeEventListener("keydown", handleDialogKeydown)' in source
    assert "previousFocus.focus()" in source
    assert "@media (max-width: 580px)" in css
    assert "@media (prefers-reduced-motion: reduce)" in css


def test_frontend_supported_sites_are_loaded_and_rendered_safely() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert 'id="supported-sites"' in html
    assert "O suporte depende da versão instalada do yt-dlp" in html
    assert "loadSupportedSites" in source
    assert "ui.sitesList.replaceChildren()" in source
    assert "item.append(name, extractor)" in source
