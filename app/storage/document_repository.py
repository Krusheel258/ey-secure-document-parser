from threading import Lock
from typing import Protocol

from app.domain.document import Document


class DocumentRepository(Protocol):
    """Where document records (metadata, status, result) live. In memory now; Postgres at I8."""

    def add(self, doc: Document) -> Document: ...
    def get(self, doc_id: str) -> Document | None: ...
    def update(self, doc: Document) -> None: ...


class InMemoryDocumentRepository:
    def __init__(self) -> None:
        self._by_id: dict[str, Document] = {}
        self._id_by_hash: dict[str, str] = {}
        self._lock = Lock()

    def add(self, doc: Document) -> Document:
        """Save a new document, or return the existing one with the same content (idempotent upload).
        Check and insert happen under one lock, so two identical uploads at once can't both be saved."""
        with self._lock:
            existing_id = self._id_by_hash.get(doc.sha256)
            if existing_id:
                return self._by_id[existing_id]
            self._by_id[doc.id] = doc
            self._id_by_hash[doc.sha256] = doc.id
            return doc

    def get(self, doc_id: str) -> Document | None:
        return self._by_id.get(doc_id)

    def update(self, doc: Document) -> None:
        with self._lock:
            self._by_id[doc.id] = doc
