"""FastAPI application entry point."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.api import router as api_router
from app.config import Settings
from app.database import Database

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_INDEX_PATH = _STATIC_DIR / "index.html"


def create_app() -> FastAPI:
    """Build the application without performing import-time filesystem writes."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        settings = Settings.from_env()
        settings.ensure_data_dir()
        database = Database(settings.database_path)
        database.initialize()
        application.state.settings = settings
        application.state.database = database
        application.title = settings.app_name
        yield

    application = FastAPI(
        title="VPS Web Downloader",
        debug=False,
        lifespan=lifespan,
    )
    application.include_router(api_router)

    @application.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/", include_in_schema=False, response_class=FileResponse)
    async def home() -> FileResponse:
        return FileResponse(_INDEX_PATH)

    return application


app = create_app()
