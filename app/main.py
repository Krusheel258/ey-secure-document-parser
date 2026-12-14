import base64
import binascii
import logging
import threading
from contextlib import asynccontextmanager
from datetime import timedelta
from functools import partial

from fastapi import FastAPI

from app.api.errors import RequestIdFilter, register_error_handling
from app.api.routes import documents, health
from app.core.config import Settings
from app.processing.classification import classifier
from app.processing.extraction.electricity_bill import extractor as electricity_bill
from app.processing.extraction.public_notice import extractor as public_notice
from app.processing.extraction.sale_deed import extractor as sale_deed
from app.processing.llm import gateway
from app.processing.llm.gateway import LlmGateway
from app.processing.llm.providers import from_settings
from app.processing.pipeline import run_pipeline
from app.processing.privacy import pii, sensitivity
from app.processing.worker import Pipeline, ProcessingWorker
from app.queueing.job_queue import InMemoryJobQueue
from app.services.document_service import DocumentService
from app.storage import postgres
from app.storage.document_repository import InMemoryDocumentRepository
from app.storage.file_store import LocalFileStore
from app.storage.vault import AESGCM, InMemoryVault, derive_subkey


def _configure_logging() -> None:
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s [req=%(request_id)s] %(name)s: %(message)s",
        )
    filt = RequestIdFilter()
    for handler in root.handlers:
        if not any(isinstance(f, RequestIdFilter) for f in handler.filters):
            handler.addFilter(filt)


@asynccontextmanager
async def lifespan(app: FastAPI):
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
        if getattr(app.state, "pool", None) is not None:
            app.state.pool.close()


def _sweep(app: FastAPI, stop: threading.Event) -> None:
    """Retention: once at startup, then every RETENTION_SWEEP_MINUTES until shutdown."""
    settings = app.state.settings
    while True:
        try:
            app.state.document_service.delete_expired(timedelta(days=settings.retention_days))
        except Exception as e:  # noqa: BLE001 a failed sweep must not kill the thread: the next one retries
            logging.getLogger(__name__).error("retention sweep failed: %s", type(e).__name__)
        if stop.wait(settings.retention_sweep_minutes * 60):
            return


def create_app(settings: Settings | None = None, pipeline: Pipeline | None = None) -> FastAPI:
    """Wiring only: build each piece once and hand it to whoever needs it.
    Bad config (rule files, LLM provider, missing/invalid master key) fails here at startup."""
    _configure_logging()
    settings = settings or Settings()
    _check_rule_files()
    master_key = _master_key(settings)
    file_key = derive_subkey(master_key, "file-store")
    vault_key = derive_subkey(master_key, "vault")

    pipeline = pipeline or partial(run_pipeline, gateway=LlmGateway(from_settings(settings)))
    files = LocalFileStore(settings.storage_dir, file_key)
    retention = timedelta(days=settings.retention_days)
    pool = None
    if settings.database_url:
        pool = postgres.connect(settings.database_url)
        repo, jobs = postgres.PostgresDocumentRepository(pool), postgres.PostgresJobQueue(pool)
        vault = postgres.PostgresVault(pool, vault_key, retention)
    else:
        logging.getLogger(__name__).warning("DATABASE_URL not set: records, vault and queue live in memory (dev only)")
        repo, jobs, vault = InMemoryDocumentRepository(), InMemoryJobQueue(), InMemoryVault(vault_key, retention)

    docs = None if settings.disable_docs else "/docs"
    redoc = None if settings.disable_docs else "/redoc"
    openapi = None if settings.disable_docs else "/openapi.json"
    app = FastAPI(
        title="EY Secure Document Parser",
        lifespan=lifespan,
        docs_url=docs,
        redoc_url=redoc,
        openapi_url=openapi,
    )
    max_bytes = settings.max_upload_mb * 1024 * 1024
    app.state.document_service = DocumentService(repo, files, jobs, vault, max_bytes=max_bytes)
    app.state.worker = ProcessingWorker(repo, files, jobs, vault, pipeline, concurrency=settings.worker_concurrency)
    app.state.jobs = jobs
    app.state.pool = pool
    app.state.models_ready = False
    app.state.api_keys = settings.api_keys
    if not settings.api_keys:
        logging.getLogger(__name__).warning(
            "API_KEYS is empty: every documents route will answer 401 (see .env.example)")
    app.state.repo, app.state.settings = repo, settings
    register_error_handling(app, max_bytes)
    app.include_router(health.router)
    app.include_router(documents.router)
    return app


def _check_rule_files() -> None:
    """Read and validate every rule file once: a typo stops startup naming the file, not the first document."""
    for load in (classifier.default_pipeline, electricity_bill.rules, electricity_bill.templates, public_notice.rules,
                 sale_deed.rules, pii.rules, pii.redaction, sensitivity.rules, gateway.steps):
        load()
    for name in gateway.steps():
        gateway.load_step(name)  # the prompt file exists and splits into [system] / [user]


def _master_key(settings: Settings) -> bytes:
    if settings.vault_master_key:
        try:
            key = base64.b64decode(settings.vault_master_key, validate=True)
        except (ValueError, binascii.Error) as e:
            raise ValueError("VAULT_MASTER_KEY must be valid base64") from e
        if len(key) != 32:
            raise ValueError(f"VAULT_MASTER_KEY must decode to 32 bytes for AES-256 (got {len(key)})")
        return key
    if settings.database_url:  # durable records with a random key = every stored file unreadable after a restart
        raise ValueError("VAULT_MASTER_KEY is required when DATABASE_URL is set (base64 of 32 random bytes)")
    logging.getLogger(__name__).warning(
        "VAULT_MASTER_KEY not set: using a random key, the vault and stored files won't survive a restart")
    return AESGCM.generate_key(bit_length=256)
