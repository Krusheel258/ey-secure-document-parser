from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from threading import Lock
from typing import Protocol


class Status(StrEnum):
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    DONE = "DONE"
    FAILED = "FAILED"


@dataclass
class Document:
    id: str
    file_type: str  # ".pdf", ".csv"...; the filename itself is not kept, it can hold PII ("Ramesh_Aadhaar.pdf")
    sha256: str
    content: bytes  # shortcut: original kept as plain bytes in memory; encrypt it when the vault lands (M2)
    status: Status = Status.QUEUED
    result: dict | None = None
    error: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class DocumentRepo(Protocol):
    def add(self, doc: Document) -> Document: ...
    def get(self, doc_id: str) -> Document | None: ...
    def update(self, doc: Document) -> None: ...


class InMemoryDocumentRepo:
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
