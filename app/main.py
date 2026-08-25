"""FastAPI application entry point."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event, Thread

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.api import router as api_router
from app.config import Settings
from app.database import Database
from app.downloader import DownloadPipeline
from app.jobs import JobRepository
from app.worker import SequentialWorker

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
        repository = JobRepository(database)
        pipeline = DownloadPipeline(
            repository,
            settings.data_dir,
            ffmpeg_location=settings.ffmpeg_location,
        )
        worker = SequentialWorker(repository, pipeline)
        application.state.settings = settings
        application.state.database = database
        application.state.repository = repository
        application.state.pipeline = pipeline
        application.state.worker = worker
        application.title = settings.app_name
        stop_event = Event()
        worker_thread: Thread | None = None
        if settings.worker_enabled:
            worker_thread = Thread(
                target=worker.run_forever,
                args=(stop_event, settings.worker_poll_interval),
                name="vwd-sequential-worker",
                daemon=False,
            )
            worker_thread.start()
        application.state.worker_stop_event = stop_event
        application.state.worker_thread = worker_thread
        try:
            yield
        finally:
            stop_event.set()
            if worker_thread is not None:
                # A running yt-dlp call is allowed to finish; the worker observes
                # the event before reserving another job, then this join completes.
                worker_thread.join()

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
