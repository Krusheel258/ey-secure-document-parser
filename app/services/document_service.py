"""Document lifecycle use cases: ingestion, lookup, retry, rehydration, and erasure."""

import hashlib
import logging
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from uuid import uuid4

from app.domain.document import Document, Status
from app.domain.errors import (
    DocumentNotFound,
    EmptyFile,
    FileTooLarge,
    InvalidStateError,
    UnsupportedFileType,
    VaultEntryGone,
)
from app.processing.privacy import pii
from app.processing.text_match import map_strings
from app.storage.job_queue import JobQueue
from app.storage.document_repository import DocumentRepository
from app.storage.file_store import FileStore, redacted_key
from app.storage.vault import Vault

ALLOWED_TYPES = {".pdf", ".png", ".jpg", ".jpeg", ".docx", ".csv", ".xlsx", ".json"}
SAFE_DOC_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
log = logging.getLogger(__name__)


def _validate_content(file_type: str, content: bytes) -> None:
    # Verify payload signatures rather than trusting file extensions alone.
    if file_type == ".pdf":
        if not content.lstrip().startswith(b"%PDF-"):
            raise UnsupportedFileType("File content does not match PDF signature")
    elif file_type == ".png":
        if not content.startswith(b"\x89PNG\r\n\x1a\n"):
            raise UnsupportedFileType("File content does not match PNG signature")
    elif file_type in (".jpg", ".jpeg"):
        if not content.startswith(b"\xff\xd8\xff"):
            raise UnsupportedFileType("File content does not match JPEG signature")
    elif file_type in (".docx", ".xlsx"):
        if not content.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            raise UnsupportedFileType(f"File content does not match {file_type} archive signature")
    elif file_type == ".json":
        if b"\x00" in content:
            raise UnsupportedFileType("Invalid binary bytes in JSON file")
        try:
            head = content.decode("utf-8-sig").lstrip()
        except UnicodeDecodeError:
            raise UnsupportedFileType("JSON file is not valid UTF-8") from None
        if not head.startswith(("{", "[")):
            raise UnsupportedFileType("File content does not look like JSON")
    elif file_type == ".csv":
        if b"\x00" in content:
            raise UnsupportedFileType("Invalid binary bytes in CSV file")
        try:
            content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise UnsupportedFileType("CSV file is not valid UTF-8") from None


class DocumentService:
    """Orchestrates upload deduplication, queue dispatch, rehydration, and erasure."""

    def __init__(self, repo: DocumentRepository, files: FileStore, jobs: JobQueue, vault: Vault,
                 max_bytes: int) -> None:
        self._repo = repo
        self._vault = vault
        self._files = files
        self._jobs = jobs
        self.max_bytes = max_bytes
        self._retry_lock = Lock()

    def upload(self, filename: str, content: bytes) -> Document:
        """Validate, store, deduplicate by SHA-256, and queue a document.

        Re-uploading an identical payload whose prior document failed re-queues
        the existing record rather than duplicating storage.

        Args:
            filename: Original uploaded filename (used only for extension check).
            content: Raw uploaded bytes.

        Returns:
            Newly queued or deduplicated ``Document``.
        """
        file_type = Path(filename).suffix.lower()
        if file_type not in ALLOWED_TYPES:
            raise UnsupportedFileType(
                f"Unsupported file type '{file_type or 'none'}'. Allowed: {sorted(ALLOWED_TYPES)}")
        if len(content) > self.max_bytes:
            raise FileTooLarge(f"File is larger than {self.max_bytes // (1024 * 1024)} MB")
        if not content:
            raise EmptyFile("File is empty")
        _validate_content(file_type, content)

        new_doc = Document(
            id=str(uuid4()), file_type=file_type,
            sha256=hashlib.sha256(content).hexdigest(), size_bytes=len(content),
        )
        # file first, then record: a record must never point to a missing file
        self._files.put(new_doc.id, content)
        doc = self._repo.add(new_doc)
        if doc is not new_doc:  # same bytes uploaded before: keep the old document, drop our extra copy
            self._files.delete(new_doc.id)
            if doc.status == Status.FAILED:
                with self._retry_lock:
                    current = self._repo.get(doc.id)
                    if current and current.status == Status.FAILED:
                        current.status, current.error = Status.QUEUED, None
                        self._repo.update(current)
                        self._jobs.enqueue(current.id)
                        return current
            return doc
        try:
            self._jobs.enqueue(doc.id)
        except Exception:
            # Roll back orphaned record/file so a failed enqueue never strands a QUEUED document.
            self._repo.delete(doc.id)
            self._files.delete(doc.id)
            raise
        return doc

    def get(self, doc_id: str) -> Document:
        """Fetch document metadata by ID, rejecting malformed identifiers."""
        if not SAFE_DOC_ID.fullmatch(doc_id):
            raise DocumentNotFound("Document not found")
        doc = self._repo.get(doc_id)
        if doc is None:
            raise DocumentNotFound("Document not found")
        return doc

    def list_documents(self, limit: int = 50, offset: int = 0, status: Status | None = None) -> list[Document]:
        """List stored documents in reverse chronological order."""
        return self._repo.list(limit=limit, offset=offset, status=status)

    def retry(self, doc_id: str, actor: str | None = None) -> Document:
        """Re-queue a ``FAILED`` document and record an audit event."""
        with self._retry_lock:
            doc = self.get(doc_id)
            if doc.status != Status.FAILED:
                raise InvalidStateError(f"Only FAILED documents can be retried (current status: {doc.status})")
            doc.status, doc.error = Status.QUEUED, None
            self._repo.update(doc)
            self._jobs.enqueue(doc.id)
            if actor:
                self._repo.audit("retry", doc.id, actor)
            return doc

    def redacted_file(self, doc_id: str) -> bytes:
        """Load the redacted PDF artifact for a completed document.

        Raises:
            DocumentNotFound: If the document is not ``DONE`` or produced no PDF.
        """
        if self.get(doc_id).status != Status.DONE:
            raise DocumentNotFound("No redacted file for this document yet")
        try:
            return self._files.get(redacted_key(doc_id))
        except FileNotFoundError:
            raise DocumentNotFound("No redacted file for this document") from None

    def rehydrated(self, doc_id: str, actor: str | None = None) -> Document:
        """Return a copy of ``doc_id`` with vault tokens restored to originals.

        The stored redacted record remains unchanged. Audits only when a completed
        document is actually rehydrated.
        """
        doc = self.get(doc_id)
        if doc.status != Status.DONE:
            return doc
        originals = self._vault.get(doc_id)
        if originals is None:
            raise VaultEntryGone("Original values are no longer kept for this document")
        if actor:
            self._repo.audit("rehydrate", doc_id, actor)
        return replace(doc, result=_restore(doc.result, originals))

    def delete_document(self, doc_id: str, actor: str | None = None) -> None:
        """Delete files, vault key material, and metadata for ``doc_id``."""
        self.get(doc_id)
        self._files.delete(doc_id)
        self._files.delete(redacted_key(doc_id))
        self._vault.delete(doc_id)
        self._repo.delete(doc_id)
        self._repo.audit("delete", doc_id, actor or "system")

    def delete_expired(self, retention: timedelta, now: datetime | None = None) -> int:
        """Delete documents older than ``retention`` and purge expired vault keys."""
        ref_now = now or datetime.now(UTC)
        expired = self._repo.created_before(ref_now - retention)
        for doc_id in expired:
            self._files.delete(doc_id)
            self._files.delete(redacted_key(doc_id))
            self._vault.delete(doc_id)
            self._repo.delete(doc_id)
            self._repo.audit("retention_delete", doc_id, "system")
        self._vault.purge_expired(ref_now)
        if expired:
            log.info("retention: deleted %d document(s)", len(expired))
        return len(expired)

    def stats(self) -> dict:
        """Return aggregate repository and queue counters."""
        return self._repo.stats()


def _restore(node, originals: dict[str, str]):
    return map_strings(node, lambda s: pii.TOKEN_RE.sub(lambda m: originals.get(m[0], m[0]), s))
