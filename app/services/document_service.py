import hashlib
from pathlib import Path
from uuid import uuid4

from app.domain.document import Document, Status
from app.domain.errors import DocumentNotFound, EmptyFile, FileTooLarge, UnsupportedFileType
from app.queueing.job_queue import JobQueue
from app.storage.document_repository import DocumentRepository
from app.storage.file_store import FileStore

ALLOWED_TYPES = {".pdf", ".png", ".jpg", ".jpeg", ".docx", ".csv", ".xlsx", ".json"}


class DocumentService:
    """The upload and lookup use cases. Knows our rules, knows nothing about HTTP."""

    def __init__(self, repo: DocumentRepository, files: FileStore, jobs: JobQueue, max_bytes: int) -> None:
        self._repo = repo
        self._files = files
        self._jobs = jobs
        self.max_bytes = max_bytes

    def upload(self, filename: str, content: bytes) -> Document:
        """validate → hash → store file → save record (dedupe) → queue for processing."""
        # shortcut: type checked by extension only; the ingest stage will check the real bytes (magic numbers)
        file_type = Path(filename).suffix.lower()
        if file_type not in ALLOWED_TYPES:
            raise UnsupportedFileType(f"Unsupported file type '{file_type or 'none'}'. Allowed: {sorted(ALLOWED_TYPES)}")
        if len(content) > self.max_bytes:
            raise FileTooLarge(f"File is larger than {self.max_bytes // (1024 * 1024)} MB")
        if not content:
            raise EmptyFile("File is empty")

        new_doc = Document(
            id=str(uuid4()), file_type=file_type,
            sha256=hashlib.sha256(content).hexdigest(), size_bytes=len(content),
        )
        # file first, then record: a record must never point to a missing file
        self._files.put(new_doc.id, content)
        doc = self._repo.add(new_doc)
        if doc is not new_doc:  # same bytes uploaded before: keep the old document, drop our extra copy
            self._files.delete(new_doc.id)
            if doc.status == Status.FAILED:  # re-uploading a failed document is the user's way to retry it
                doc.status, doc.error = Status.QUEUED, None
                self._repo.update(doc)
                self._jobs.enqueue(doc.id)
            return doc
        self._jobs.enqueue(doc.id)
        return doc

    def get(self, doc_id: str) -> Document:
        doc = self._repo.get(doc_id)
        if doc is None:
            raise DocumentNotFound("Document not found")
        return doc
