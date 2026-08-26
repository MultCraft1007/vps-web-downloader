"""Supported-site catalog derived from the installed yt-dlp extractors."""

from __future__ import annotations

from functools import lru_cache

from fastapi import APIRouter
from pydantic import BaseModel
from yt_dlp import version as yt_dlp_version  # type: ignore[import-untyped]
from yt_dlp.extractor import gen_extractor_classes  # type: ignore[import-untyped]

router = APIRouter(prefix="/api", tags=["sites"])

SUPPORT_WARNING = (
    "O suporte depende da versão instalada do yt-dlp e pode variar conforme "
    "o site e o conteúdo. Alguns itens podem exigir autenticação ou estar indisponíveis."
)


class SupportedSite(BaseModel):
    """A user-facing extractor entry."""

    name: str
    extractor: str


class SupportedSitesResponse(BaseModel):
    """Versioned snapshot of the locally installed extractor catalog."""

    yt_dlp_version: str
    warning: str
    sites: list[SupportedSite]


@lru_cache(maxsize=1)
def supported_sites_catalog() -> SupportedSitesResponse:
    """Build and cache a stable catalog from yt-dlp's extractor registry."""

    sites_by_name: dict[str, SupportedSite] = {}
    for extractor_class in gen_extractor_classes():
        description = extractor_class.IE_DESC
        extractor_name = extractor_class.IE_NAME
        if (
            not isinstance(description, str)
            or not description.strip()
            or not isinstance(extractor_name, str)
            or not extractor_name.strip()
            or getattr(extractor_class, "_WORKING", True) is False
        ):
            continue

        name = " ".join(description.split())
        sites_by_name.setdefault(
            name.casefold(),
            SupportedSite(name=name, extractor=extractor_name),
        )

    return SupportedSitesResponse(
        yt_dlp_version=yt_dlp_version.__version__,
        warning=SUPPORT_WARNING,
        sites=sorted(sites_by_name.values(), key=lambda site: site.name.casefold()),
    )


@router.get("/sites", response_model=SupportedSitesResponse)
async def list_supported_sites() -> SupportedSitesResponse:
    """Return the catalog supported by this running yt-dlp installation."""

    return supported_sites_catalog()
