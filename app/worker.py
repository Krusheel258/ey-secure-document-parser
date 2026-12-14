"""Standalone worker process entrypoint (`python -m app.worker`) for horizontal scaling."""

import logging
import signal
import threading
from datetime import timedelta

from app.core.bootstrap import (
    build_pipeline,
    build_storage,
    check_rule_files,
    configure_logging,
    master_key,
)
from app.core.config import Settings
from app.processing.privacy import pii
from app.processing.worker import ProcessingWorker
from app.services.document_service import DocumentService

log = logging.getLogger(__name__)


def main() -> None:
    """Start a durable worker process and retention sweeper until SIGTERM/SIGINT."""
    configure_logging()
    settings = Settings()
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is required to run the standalone worker")
    check_rule_files()
    key = master_key(settings)

    pii.warmup()
    pool, repo, jobs, vault, files = build_storage(settings, key)
    retention = timedelta(days=settings.retention_days)
    svc = DocumentService(repo, files, jobs, vault, max_bytes=settings.max_upload_mb * 1024 * 1024)
    worker = ProcessingWorker(
        repo, files, jobs, vault, build_pipeline(settings), concurrency=settings.worker_concurrency)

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
            except Exception as e:  # noqa: BLE001 Keep sweeper loop alive across transient errors.
                log.error("retention sweep failed: %s", type(e).__name__)
            stop.wait(settings.retention_sweep_minutes * 60)
    finally:
        worker.stop()
        if pool is not None:
            pool.close()
        log.info("worker stopped")


if __name__ == "__main__":  # self-check: python -m app.processing.extraction.amounts
    main()
