import base64
import logging
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI

from app.api.errors import register_error_handling
from app.api.routes import documents, health
from app.core.config import Settings
from app.processing.pipeline import run_pipeline
from app.processing.processing_worker import Pipeline, ProcessingWorker
from app.queueing.job_queue import InMemoryJobQueue
from app.services.document_service import DocumentService
from app.storage.document_repository import InMemoryDocumentRepository
from app.storage.file_store import LocalFileStore
from app.storage.vault import AESGCM, InMemoryVault


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.worker.start()  # the worker runs for the app's whole life
    yield
    app.state.worker.stop()


def create_app(settings: Settings | None = None, pipeline: Pipeline = run_pipeline) -> FastAPI:
    """Wiring only: build each piece once and hand it to whoever needs it.
    Swapping in Postgres/S3 later means changing the lines below, nothing else."""
    settings = settings or Settings()
    repo = InMemoryDocumentRepository()
    master_key = _master_key(settings)
    files = LocalFileStore(settings.storage_dir, master_key)
    jobs = InMemoryJobQueue()
    vault = InMemoryVault(master_key, timedelta(days=settings.vault_retention_days))

    app = FastAPI(title="EY Secure Document Parser", lifespan=lifespan)
    max_bytes = settings.max_upload_mb * 1024 * 1024
    app.state.document_service = DocumentService(repo, files, jobs, vault, max_bytes=max_bytes)
    app.state.worker = ProcessingWorker(repo, files, jobs, vault, pipeline)
    app.state.api_keys = settings.api_keys
    register_error_handling(app, max_bytes)
    app.include_router(health.router)
    app.include_router(documents.router)
    return app


def _master_key(settings: Settings) -> bytes:
    if settings.vault_master_key:
        return base64.b64decode(settings.vault_master_key)
    logging.getLogger(__name__).warning("VAULT_MASTER_KEY not set: using a random key, the vault and stored files won't survive a restart")
    return AESGCM.generate_key(bit_length=256)


logging.basicConfig(level=logging.INFO)  # else Python drops INFO lines, including the rehydrate audit trail
app = create_app()
