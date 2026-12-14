"""Standalone worker process entrypoint (`python -m app.worker`) for horizontal scaling."""

import logging
import signal
import threading
from datetime import timedelta
from functools import partial

from app.core.config import Settings
from app.main import _check_rule_files, _configure_logging, _master_key
from app.processing.llm.gateway import LlmGateway
from app.processing.llm.providers import from_settings
from app.processing.pipeline import run_pipeline
from app.processing.privacy import pii
from app.processing.worker import ProcessingWorker
from app.services.document_service import DocumentService
from app.storage import postgres
from app.storage.file_store import LocalFileStore
from app.storage.vault import derive_subkey

log = logging.getLogger(__name__)


def main() -> None:
    """Start a durable worker process and retention sweeper until SIGTERM/SIGINT."""
    _configure_logging()
    settings = Settings()
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is required to run the standalone worker")
    _check_rule_files()
    master_key = _master_key(settings)
    file_key = derive_subkey(master_key, "file-store")
    vault_key = derive_subkey(master_key, "vault")

    pii.warmup()
    pool = postgres.connect(settings.database_url)
    repo = postgres.PostgresDocumentRepository(pool)
    jobs = postgres.PostgresJobQueue(pool)
    retention = timedelta(days=settings.retention_days)
    vault = postgres.PostgresVault(pool, vault_key, retention)
    files = LocalFileStore(settings.storage_dir, file_key)
    svc = DocumentService(repo, files, jobs, vault, max_bytes=settings.max_upload_mb * 1024 * 1024)
    pipeline = partial(run_pipeline, gateway=LlmGateway(from_settings(settings)))
    worker = ProcessingWorker(repo, files, jobs, vault, pipeline, concurrency=settings.worker_concurrency)

    stop = threading.Event()

    def _shutdown(*_args) -> None:
        log.info("shutdown signal received, draining worker")
        stop.set()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    worker.start()
    log.info("worker started (concurrency=%d)", settings.worker_concurrency)
    try:
        while not stop.is_set():
            try:
                svc.delete_expired(retention)
            except Exception as e:  # noqa: BLE001
                log.error("retention sweep failed: %s", type(e).__name__)
            stop.wait(settings.retention_sweep_minutes * 60)
    finally:
        worker.stop()
        pool.close()
        log.info("worker stopped")


if __name__ == "__main__":
    main()
