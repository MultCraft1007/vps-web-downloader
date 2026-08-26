from collections.abc import Iterator

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import sites


class _AlphaExtractor:
    IE_NAME = "alpha"
    IE_DESC = "Alpha Video"
    _WORKING = True


class _DuplicateAlphaExtractor:
    IE_NAME = "alpha:embed"
    IE_DESC = "  Alpha   Video "
    _WORKING = True


class _HelperExtractor:
    IE_NAME = "helper"
    IE_DESC = None
    _WORKING = True


class _BrokenExtractor:
    IE_NAME = "broken"
    IE_DESC = "Broken Site"
    _WORKING = False


class _ZuluExtractor:
    IE_NAME = "zulu"
    IE_DESC = "Zulu Audio"
    _WORKING = True


def _fake_extractors() -> Iterator[type]:
    yield _ZuluExtractor
    yield _HelperExtractor
    yield _DuplicateAlphaExtractor
    yield _BrokenExtractor
    yield _AlphaExtractor


def test_supported_sites_catalog_is_derived_deduplicated_and_sorted(monkeypatch) -> None:
    monkeypatch.setattr(sites, "gen_extractor_classes", _fake_extractors)
    sites.supported_sites_catalog.cache_clear()

    catalog = sites.supported_sites_catalog()

    assert [site.name for site in catalog.sites] == ["Alpha Video", "Zulu Audio"]
    assert [site.extractor for site in catalog.sites] == ["alpha:embed", "zulu"]
    assert catalog.yt_dlp_version
    assert "pode variar" in catalog.warning
    sites.supported_sites_catalog.cache_clear()


def test_supported_sites_endpoint_returns_versioned_public_catalog(monkeypatch) -> None:
    monkeypatch.setattr(sites, "gen_extractor_classes", _fake_extractors)
    sites.supported_sites_catalog.cache_clear()
    application = FastAPI()
    application.include_router(sites.router)

    with TestClient(application) as client:
        response = client.get("/api/sites")

    assert response.status_code == 200
    assert response.json()["sites"] == [
        {"name": "Alpha Video", "extractor": "alpha:embed"},
        {"name": "Zulu Audio", "extractor": "zulu"},
    ]
    assert "yt_dlp_version" in response.json()
    assert "pode variar" in response.json()["warning"]
    sites.supported_sites_catalog.cache_clear()
