"""Document metadata, LLM telemetry, and audit event repository."""

from collections import Counter
from datetime import datetime
from threading import Lock
from typing import Protocol

from app.domain.document import Document, Status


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

    def record_llm_calls(self, doc_id: str, calls: list[dict]) -> None:
        """Replace recorded LLM invocation telemetry for ``doc_id``."""
        ...

    def audit(self, event: str, doc_id: str | None, actor: str | None) -> None:
        """Append a security/lifecycle audit event."""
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


class InMemoryDocumentRepository:
    """Thread-safe in-memory ``DocumentRepository`` for local runs and unit tests."""

    def __init__(self) -> None:
        """Initialize empty stores and synchronization lock."""
        self._by_id: dict[str, Document] = {}
        self._id_by_hash: dict[str, str] = {}
        self._lock = Lock()
        self.llm_calls: list[dict] = []
        self.audit_events: list[tuple] = []

    def add(self, doc: Document) -> Document:
        """Insert ``doc`` idempotently under lock keyed by SHA-256."""
        with self._lock:
            existing_id = self._id_by_hash.get(doc.sha256)
            if existing_id:
                return self._by_id[existing_id]
            self._by_id[doc.id] = doc
            self._id_by_hash[doc.sha256] = doc.id
            return doc

    def get(self, doc_id: str) -> Document | None:
        """Return the document with ``doc_id``, or ``None`` if absent."""
        with self._lock:
            return self._by_id.get(doc_id)

    def list(self, limit: int = 50, offset: int = 0, status: Status | None = None) -> list[Document]:
        """Return paginated documents sorted by descending creation timestamp."""
        with self._lock:
            docs = sorted(self._by_id.values(), key=lambda d: d.created_at, reverse=True)
            if status is not None:
                docs = [d for d in docs if d.status == status]
            return docs[offset:offset + limit]

    def update(self, doc: Document) -> None:
        """Overwrite stored state for ``doc``."""
        with self._lock:
            self._by_id[doc.id] = doc

    def record_llm_calls(self, doc_id: str, calls: list[dict]) -> None:
        """Replace prior LLM call records for ``doc_id`` with ``calls``."""
        with self._lock:
            self.llm_calls = [c for c in self.llm_calls if c.get("doc_id") != doc_id]
            self.llm_calls += [{"doc_id": doc_id, **c} for c in calls]

    def audit(self, event: str, doc_id: str | None, actor: str | None) -> None:
        """Record an audit tuple ``(event, doc_id, actor)``."""
        with self._lock:
            self.audit_events.append((event, doc_id, actor))

    def created_before(self, cutoff: datetime) -> list[str]:
        """Return IDs of documents created prior to ``cutoff``."""
        with self._lock:
            return [d.id for d in self._by_id.values() if d.created_at < cutoff]

    def delete(self, doc_id: str) -> None:
        """Delete ``doc_id`` and its SHA-256 index entry if present."""
        with self._lock:
            if doc := self._by_id.pop(doc_id, None):
                self._id_by_hash.pop(doc.sha256, None)

    def stats(self) -> dict:
        """Return aggregated document, redaction, and LLM outcome metrics."""
        with self._lock:
            docs = list(self._by_id.values())
            calls = list(self.llm_calls)
        results = [d.result for d in docs if d.result]
        redactions: Counter[str] = Counter()
        for r in results:
            for k, v in (r.get("redaction_counts") or {}).items():
                redactions[k] += int(v)
        return {
            "documents_by_status": dict(Counter(str(d.status) for d in docs)),
            "documents_by_type": dict(Counter(r.get("document_type") for r in results)),
            "documents_by_sensitivity": dict(Counter(r.get("sensitivity_level") for r in results)),
            "redaction_counts": dict(redactions),
            "llm_calls_by_outcome": dict(Counter(c["outcome"] for c in calls)),
            "jobs_waiting": None,
            "jobs_dead": None,
        }
