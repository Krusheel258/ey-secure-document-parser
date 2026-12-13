import logging
import queue
import threading
from collections.abc import Callable

from app.store.documents import Document, DocumentRepo, Status

log = logging.getLogger(__name__)


class Worker:
    """Takes document ids off a queue and runs the pipeline on each, one at a time, in a background thread.
    shortcut: in-process queue, so jobs are lost on restart; Postgres SKIP LOCKED queue at I8."""

    def __init__(self, repo: DocumentRepo, pipeline: Callable[[Document], dict]) -> None:
        self._repo = repo
        self._pipeline = pipeline
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._queue.put(None)  # None = "no more work", the thread exits its loop
        self._thread.join(timeout=5)

    def submit(self, doc_id: str) -> None:
        self._queue.put(doc_id)

    def _run(self) -> None:
        while (doc_id := self._queue.get()) is not None:
            doc = self._repo.get(doc_id)
            doc.status = Status.PROCESSING
            self._repo.update(doc)
            try:
                doc.result = self._pipeline(doc)
                doc.status = Status.DONE
            except Exception as e:
                # only the error type: messages and tracebacks can carry document text (PII)
                log.error("document %s failed: %s", doc_id, type(e).__name__)
                doc.status, doc.error = Status.FAILED, type(e).__name__
            self._repo.update(doc)
