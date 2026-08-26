"""FastAPI application entry point."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from threading import Event, Thread

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import router as api_router
from app.capacity import DiskSpaceGuard
from app.cleanup import CleanupService, recover_after_restart
from app.config import Settings
from app.database import Database
from app.downloader import DownloadPipeline
from app.jobs import JobRepository
from app.rate_limit import InMemoryRateLimiter
from app.sites import router as sites_router
from app.storage import JobStorage
from app.worker import SequentialWorker

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_INDEX_PATH = _STATIC_DIR / "index.html"
logger = logging.getLogger(__name__)


def _run_cleanup_forever(
    cleanup: CleanupService,
    stop_event: Event,
    interval: float,
) -> None:
    """Run cleanup periodically, isolating each pass from later passes."""

    while not stop_event.wait(interval):
        try:
            cleanup.run_once()
        except Exception:
            logger.exception("Periodic cleanup pass failed")


def create_app() -> FastAPI:
    """Build the application without performing import-time filesystem writes."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        settings = Settings.from_env()
        settings.ensure_data_dir()
        database = Database(settings.database_path)
        database.initialize()
        repository = JobRepository(
            database,
            ready_ttl=timedelta(minutes=settings.job_ttl_minutes),
        )
        storage = JobStorage(settings.data_dir)
        recovery_report = recover_after_restart(repository, storage)
        cleanup = CleanupService(repository, storage)
        try:
            initial_cleanup_report = cleanup.run_once()
        except Exception:
            logger.exception("Initial cleanup pass failed")
            initial_cleanup_report = None
        pipeline = DownloadPipeline(
            repository,
            storage=storage,
            ffmpeg_location=settings.ffmpeg_location,
        )
        disk_guard = DiskSpaceGuard.from_gigabytes(
            settings.data_dir,
            settings.min_free_disk_gb,
        )
        worker = SequentialWorker(repository, pipeline, disk_guard=disk_guard)
        rate_limiter = InMemoryRateLimiter()
        application.state.settings = settings
        application.state.database = database
        application.state.repository = repository
        application.state.storage = storage
        application.state.pipeline = pipeline
        application.state.worker = worker
        application.state.disk_guard = disk_guard
        application.state.rate_limiter = rate_limiter
        application.state.cleanup = cleanup
        application.state.recovery_report = recovery_report
        application.state.initial_cleanup_report = initial_cleanup_report
        application.title = settings.app_name
        worker_stop_event = Event()
        cleanup_stop_event = Event()
        worker_thread: Thread | None = None
        cleanup_thread = Thread(
            target=_run_cleanup_forever,
            args=(cleanup, cleanup_stop_event, settings.cleanup_interval),
            name="vwd-cleanup-worker",
            daemon=False,
        )
        cleanup_thread.start()
        if settings.worker_enabled:
            worker_thread = Thread(
                target=worker.run_forever,
                args=(worker_stop_event, settings.worker_poll_interval),
                name="vwd-sequential-worker",
                daemon=False,
            )
            worker_thread.start()
        application.state.worker_stop_event = worker_stop_event
        application.state.worker_thread = worker_thread
        application.state.cleanup_stop_event = cleanup_stop_event
        application.state.cleanup_thread = cleanup_thread
        try:
            yield
        finally:
            worker_stop_event.set()
            cleanup_stop_event.set()
            cleanup_thread.join()
            if worker_thread is not None:
                # A running yt-dlp call is allowed to finish; the worker observes
                # the event before reserving another job, then this join completes.
                worker_thread.join()

    application = FastAPI(
        title="VPS Web Downloader",
        debug=False,
        lifespan=lifespan,
    )
    application.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")
    application.include_router(api_router)
    application.include_router(sites_router)

    @application.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/", include_in_schema=False, response_class=FileResponse)
    async def home() -> FileResponse:
        return FileResponse(_INDEX_PATH)

    return application


app = create_app()
