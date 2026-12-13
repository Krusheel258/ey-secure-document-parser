import logging
import threading
from collections.abc import Callable

from app.domain.document import Document, Status
from app.queueing.job_queue import JobQueue
from app.storage.document_repository import DocumentRepository
from app.storage.file_store import FileStore

log = logging.getLogger(__name__)

Pipeline = Callable[[Document, bytes], tuple[dict, dict[str, str]]]  # (result, token → original)


class ProcessingWorker:
    """Background consumer: takes document ids off the JobQueue, loads the file, runs the pipeline,
    and records the outcome. One thread, one document at a time."""

    def __init__(self, repo: DocumentRepository, files: FileStore, jobs: JobQueue, pipeline: Pipeline) -> None:
        self._repo = repo
        self._files = files
        self._jobs = jobs
        self._pipeline = pipeline
        self._thread = threading.Thread(target=self._run, name="processing-worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._jobs.close()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        while (doc_id := self._jobs.dequeue()) is not None:
            self._process(doc_id)

    def _process(self, doc_id: str) -> None:
        doc = self._repo.get(doc_id)
        doc.status = Status.PROCESSING
        self._repo.update(doc)
        try:
            doc.result, _originals = self._pipeline(doc, self._files.get(doc_id))  # vault: next commit
            doc.status = Status.DONE
        except Exception as e:
            # only the error type: messages and tracebacks can carry document text (PII)
            log.error("document %s failed: %s", doc_id, type(e).__name__)
            doc.status, doc.error = Status.FAILED, type(e).__name__
        self._repo.update(doc)
