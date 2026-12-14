"""Background worker pool executing document processing jobs."""

import logging
import random
import threading
from collections.abc import Callable

from app.domain.document import Document, Status
from app.storage.file_store import redacted_key
from app.storage.protocols import DocumentRepository, FileStore, JobQueue, Vault

log = logging.getLogger(__name__)

# (result, token → original, redacted file)
Pipeline = Callable[[Document, bytes], tuple[dict, dict[str, str], bytes | None]]


class ProcessingWorker:
    """Thread pool claiming document IDs from ``JobQueue`` and persisting results."""

    MAX_ATTEMPTS = 3  # a job claimed this often crashed the worker every time (OOM, kill): fail it
    BACKOFF_S = 2.0  # after an infrastructure error (DB down), before trying again
    MAX_BACKOFF_S = 30.0

    def __init__(self, repo: DocumentRepository, files: FileStore, jobs: JobQueue, vault: Vault,
                 pipeline: Pipeline, concurrency: int = 1) -> None:
        """Initialize the worker pool with storage, queue, and processing callable."""
        self._repo = repo
        self._vault = vault
        self._files = files
        self._jobs = jobs
        self._pipeline = pipeline
        self._concurrency = max(1, concurrency)
        self._stopping = threading.Event()
        self._threads = [
            threading.Thread(target=self._run, name=f"processing-worker-{i}", daemon=True)
            for i in range(self._concurrency)
        ]

    @property
    def alive(self) -> bool:
        """Whether all worker threads are currently alive."""
        return all(t.is_alive() for t in self._threads)

    def start(self) -> None:
        """Start background worker threads."""
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        """Close the queue and wait briefly for worker threads to drain."""
        self._stopping.set()
        self._jobs.close()
        for t in self._threads:
            t.join(timeout=5)

    def backoff_delay(self, attempt: int) -> float:
        """Compute bounded jittered exponential backoff delay for retry ``attempt``."""
        if self.BACKOFF_S <= 0:
            return 0.0
        base = min(self.MAX_BACKOFF_S, self.BACKOFF_S * (2 ** max(0, attempt - 1)))
        return round(base * random.uniform(0.8, 1.2), 3)

    def _run(self) -> None:
        while not self._stopping.is_set():
            job = None
            try:
                job = self._jobs.dequeue()
                if job is None:
                    return
                if job.attempt > self.MAX_ATTEMPTS:
                    self._finish(job.doc_id, error="TooManyAttempts")
                else:
                    self._process(job.doc_id)
                self._jobs.done(job.doc_id)  # after the outcome is saved: a crash before this re-runs the document
            except Exception as e:  # noqa: BLE001
                # the database or file store failed, not the document: keep the thread alive, don't ack
                log.error("worker loop error, retrying: %s", type(e).__name__)
                delay = self.backoff_delay(job.attempt if job else 1)
                if job is not None:
                    try:
                        self._jobs.nack(job.doc_id, delay_s=delay)
                    except Exception:  # noqa: BLE001
                        # the queue may be down too: its visibility timeout hands the job out again
                        log.warning("nack failed for %s; lease timeout will retry it", job.doc_id)
                self._stopping.wait(delay)

    def _process(self, doc_id: str) -> None:
        doc = self._repo.get(doc_id)
        if doc is None or doc.status == Status.DONE:
            return
        doc.status = Status.PROCESSING
        self._repo.update(doc)
        try:
            doc.result, originals, redacted = self._pipeline(doc, self._files.get(doc_id))
        except Exception as e:  # noqa: BLE001 Document-level error is terminal for this upload.
            # Store only exception class names so document PII never reaches error fields or logs.
            # only the error type: messages and tracebacks can carry document text (PII)
            log.error("document %s failed: %s", doc_id, type(e).__name__)
            doc.status, doc.error = Status.FAILED, type(e).__name__
            self._repo.update(doc)
            return
        if self._repo.get(doc_id) is None:
            return
        self._vault.put(doc_id, originals)  # before DONE: a DONE document can always be rehydrated
        if redacted is not None:
            self._files.put(redacted_key(doc_id), redacted)
        llm_calls = [s for s in doc.result.get("processing_trace", []) if s.get("stage") == "llm"]
        self._repo.record_llm_calls(doc_id, llm_calls)
        doc.status = Status.DONE
        self._repo.update(doc)

    def _finish(self, doc_id: str, error: str) -> None:
        if (doc := self._repo.get(doc_id)) is not None:
            log.error("document %s failed: %s", doc_id, error)
            doc.status, doc.error = Status.FAILED, error
            self._repo.update(doc)
