from contextlib import asynccontextmanager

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
    files = LocalFileStore(settings.storage_dir)
    jobs = InMemoryJobQueue()

    app = FastAPI(title="EY Secure Document Parser", lifespan=lifespan)
    max_bytes = settings.max_upload_mb * 1024 * 1024
    app.state.document_service = DocumentService(repo, files, jobs, max_bytes=max_bytes)
    app.state.worker = ProcessingWorker(repo, files, jobs, pipeline)
    register_error_handling(app, max_bytes)
    app.include_router(health.router)
    app.include_router(documents.router)
    return app


app = create_app()
