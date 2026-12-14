"""FastAPI application factory and process lifecycle management."""

import logging
import threading
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.api.errors import register_error_handling
from app.api.routes import documents, health
from app.core.bootstrap import (
    build_pipeline,
    build_storage,
    check_rule_files,
    configure_logging,
    master_key,
)
from app.core.config import Settings
from app.processing.privacy import pii
from app.processing.worker import Pipeline, ProcessingWorker
from app.services.document_service import DocumentService

UI_PAGE = Path(__file__).parent / "api/static/index.html"  # one static page calling the same API


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage NLP warmup, worker/sweeper threads, and database pool shutdown."""
    pii.warmup()
    app.state.models_ready = True
    stop = threading.Event()
    if app.state.settings.run_worker:
        app.state.worker.start()
        threading.Thread(target=_sweep, args=(app, stop), name="retention-sweeper", daemon=True).start()
    try:
        yield
    finally:
        stop.set()
        if app.state.settings.run_worker:
            app.state.worker.stop()
        elif hasattr(app.state, "jobs"):
            app.state.jobs.close()
        if getattr(app.state, "pool", None) is not None:
            app.state.pool.close()


def _sweep(app: FastAPI, stop: threading.Event) -> None:
    settings = app.state.settings
    while True:
        try:
            app.state.document_service.delete_expired(timedelta(days=settings.retention_days))
        except Exception as e:  # noqa: BLE001 Keep the sweeper loop alive across transient errors.
            logging.getLogger(__name__).error("retention sweep failed: %s", type(e).__name__)
        if stop.wait(settings.retention_sweep_minutes * 60):
            return


def create_app(settings: Settings | None = None, pipeline: Pipeline | None = None) -> FastAPI:
    """Wire dependencies and return a configured FastAPI application."""
    configure_logging()
    settings = settings or Settings()
    check_rule_files()
    key = master_key(settings)
    pool, repo, jobs, vault, files = build_storage(settings, key)
    resolved_pipeline = pipeline or build_pipeline(settings)

    docs = None if settings.disable_docs else "/docs"
    redoc = None if settings.disable_docs else "/redoc"
    openapi = None if settings.disable_docs else "/openapi.json"
    app = FastAPI(
        title="EY Secure Document Parser",
        version="1.0.0",
        description=(
            "Upload a document → it is classified, its fields extracted, PII detected and replaced by tokens "
            "before any external LLM sees it. Press **Authorize** and paste an `X-API-Key` from `API_KEYS`: "
            "a `reader` key sees redacted results only; a `rehydrator` key may call `?rehydrate=true` (audited). "
            "One-page UI at `/`."
        ),
        lifespan=lifespan,
        docs_url=docs,
        redoc_url=redoc,
        openapi_url=openapi,
    )
    max_bytes = settings.max_upload_mb * 1024 * 1024
    app.state.document_service = DocumentService(repo, files, jobs, vault, max_bytes=max_bytes)
    app.state.worker = ProcessingWorker(
        repo, files, jobs, vault, resolved_pipeline, concurrency=settings.worker_concurrency
    )
    app.state.jobs = jobs
    app.state.pool = pool
    app.state.models_ready = False
    app.state.api_keys = settings.api_keys
    if not settings.api_keys:
        logging.getLogger(__name__).warning(
            "API_KEYS is empty: every documents route will answer 401 (see .env.example)"
        )
    app.state.repo, app.state.settings = repo, settings
    register_error_handling(app, max_bytes)
    app.include_router(health.router)
    app.include_router(documents.router)
    app.add_api_route("/", lambda: FileResponse(UI_PAGE), include_in_schema=False)
    return app
