import hashlib
import logging
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from app.domain.document import Document, Status
from app.domain.errors import (
    DocumentNotFound,
    EmptyFile,
    FileTooLarge,
    UnsupportedFileType,
    VaultEntryGone,
)
from app.queueing.job_queue import JobQueue
from app.storage.document_repository import DocumentRepository
from app.storage.file_store import FileStore, redacted_key
from app.storage.vault import Vault

ALLOWED_TYPES = {".pdf", ".png", ".jpg", ".jpeg", ".docx", ".csv", ".xlsx", ".json"}
TOKEN = re.compile(r"<[A-Z_]+_\d+>")  # <PERSON_1>, <IN_PAN_2>…
log = logging.getLogger(__name__)


class DocumentService:
    """The upload and lookup use cases. Knows our rules, knows nothing about HTTP."""

    def __init__(self, repo: DocumentRepository, files: FileStore, jobs: JobQueue, vault: Vault,
                 max_bytes: int) -> None:
        self._repo = repo
        self._vault = vault
        self._files = files
        self._jobs = jobs
        self.max_bytes = max_bytes

    def upload(self, filename: str, content: bytes) -> Document:
        """validate → hash → store file → save record (dedupe) → queue for processing."""
        # shortcut: type checked by extension only; the ingest stage will check the real bytes (magic numbers)
        file_type = Path(filename).suffix.lower()
        if file_type not in ALLOWED_TYPES:
            raise UnsupportedFileType(
                f"Unsupported file type '{file_type or 'none'}'. Allowed: {sorted(ALLOWED_TYPES)}")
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

    def redacted_file(self, doc_id: str) -> bytes:
        """The document itself with every hidden value removed (PDF). Not there until DONE, nor for structured
        files (their result is the redacted copy) or when redaction failed closed (see processing_trace)."""
        if self.get(doc_id).status != Status.DONE:
            raise DocumentNotFound("No redacted file for this document yet")
        try:
            return self._files.get(redacted_key(doc_id))
        except FileNotFoundError:
            raise DocumentNotFound("No redacted file for this document") from None

    def rehydrated(self, doc_id: str) -> Document:
        """A copy of the document with every token swapped back for its original. The stored result is untouched."""
        doc = self.get(doc_id)
        if doc.status != Status.DONE:
            return doc  # nothing to put back yet
        originals = self._vault.get(doc_id)
        if originals is None:
            raise VaultEntryGone("Original values are no longer kept for this document")
        return replace(doc, result=_restore(doc.result, originals))

    def delete_expired(self, retention: timedelta, now: datetime | None = None) -> int:
        """Retention: every document older than `retention` loses its original file, redacted file, vault entry
        and record. Files and vault first: a record left behind by a crash is found and deleted on the next sweep."""
        expired = self._repo.created_before((now or datetime.now(UTC)) - retention)
        for doc_id in expired:
            self._files.delete(doc_id)
            self._files.delete(redacted_key(doc_id))
            self._vault.delete(doc_id)
            self._repo.delete(doc_id)
            self._repo.audit("retention_delete", doc_id, "system")
        if expired:
            log.info("retention: deleted %d document(s)", len(expired))
        return len(expired)


def _restore(node, originals: dict[str, str]):
    """Walks any result shape (tables now, extracted fields later) and replaces tokens inside strings."""
    if isinstance(node, str):
        return TOKEN.sub(lambda m: originals.get(m[0], m[0]), node)
    if isinstance(node, list):
        return [_restore(n, originals) for n in node]
    if isinstance(node, dict):
        return {k: _restore(v, originals) for k, v in node.items()}
    return node
