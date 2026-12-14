"""Persistence and job queue contracts shared by all storage backends."""

from datetime import datetime
from typing import NamedTuple, Protocol

from app.domain.document import Document, Status


class Job(NamedTuple):
    """A single document processing lease claimed by a worker."""

    doc_id: str
    attempt: int


class DocumentRepository(Protocol):
    """Persistence contract for document records, LLM telemetry, and audit logs."""

    def add(self, doc: Document) -> Document:
        """Persist ``doc`` or return the existing document with the same SHA-256."""
        ...

    def get(self, doc_id: str) -> Document | None:
        """Look up a document by ID."""
        ...

    def list(self, limit: int = 50, offset: int = 0, status: Status | None = None) -> list[Document]:
        """List documents newest-first, optionally filtered by status."""
        ...

    def update(self, doc: Document) -> None:
        """Persist updated status, result, and error fields for an existing document."""
        ...

    def requeue_failed(self, doc_id: str) -> bool:
        """Atomically move ``doc_id`` from FAILED to QUEUED; False if it was not FAILED."""
        ...

    def record_llm_calls(self, doc_id: str, calls: list[dict]) -> None:
        """Replace recorded LLM invocation telemetry for ``doc_id``."""
        ...

    def audit(self, event: str, doc_id: str | None, actor: str | None) -> None:
        """Append a security or lifecycle audit event."""
        ...

    def created_before(self, cutoff: datetime) -> list[str]:
        """Return IDs of documents created strictly before ``cutoff``."""
        ...

    def delete(self, doc_id: str) -> None:
        """Remove a document record by ID."""
        ...

    def stats(self) -> dict:
        """Compute aggregate operational counts across documents and LLM calls."""
        ...


class FileStore(Protocol):
    """Binary storage contract for encrypted document artifacts."""

    def put(self, key: str, content: bytes) -> None:
        """Persist encrypted bytes under ``key``."""
        ...

    def get(self, key: str) -> bytes:
        """Load and decrypt bytes stored under ``key``."""
        ...

    def delete(self, key: str) -> None:
        """Remove stored bytes for ``key`` if present."""
        ...


class Vault(Protocol):
    """Encrypted token-to-original store supporting expiration and erasure."""

    def put(self, doc_id: str, originals: dict[str, str]) -> None:
        """Encrypt and store token mappings for ``doc_id``."""
        ...

    def get(self, doc_id: str) -> dict[str, str] | None:
        """Return decrypted token mappings, or ``None`` if absent or expired."""
        ...

    def delete(self, doc_id: str) -> None:
        """Delete key material and/or ciphertext for ``doc_id``."""
        ...

    def purge_expired(self, now: datetime | None = None) -> int:
        """Remove expired entries and return the count deleted."""
        ...


class JobQueue(Protocol):
    """Queue of document IDs awaiting background processing."""

    def enqueue(self, doc_id: str) -> None:
        """Schedule a document for processing."""
        ...

    def dequeue(self) -> Job | None:
        """Block until the next job is available or the queue is closed."""
        ...

    def done(self, doc_id: str) -> None:
        """Acknowledge completion so a crashed worker's lease is not retried."""
        ...

    def nack(self, doc_id: str, delay_s: float = 0.0) -> None:
        """Release a claimed job for retry after an optional backoff delay."""
        ...

    def close(self) -> None:
        """Signal waiting consumers to stop draining the queue."""
        ...
