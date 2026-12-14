from collections import Counter
from datetime import datetime
from threading import Lock
from typing import Protocol

from app.domain.document import Document, Status


class DocumentRepository(Protocol):
    """Where document records (metadata, status, result) live, plus the LLM call log and audit events.
    In memory (tests, no DATABASE_URL) or Postgres (app/storage/postgres.py)."""

    def add(self, doc: Document) -> Document: ...
    def get(self, doc_id: str) -> Document | None: ...
    def list(self, limit: int = 50, offset: int = 0, status: Status | None = None) -> list[Document]: ...
    def update(self, doc: Document) -> None: ...
    def record_llm_calls(self, doc_id: str, calls: list[dict]) -> None: ...
    def audit(self, event: str, doc_id: str | None, actor: str | None) -> None: ...
    def created_before(self, cutoff: datetime) -> list[str]: ...
    def delete(self, doc_id: str) -> None: ...
    def stats(self) -> dict: ...


class InMemoryDocumentRepository:
    def __init__(self) -> None:
        self._by_id: dict[str, Document] = {}
        self._id_by_hash: dict[str, str] = {}
        self._lock = Lock()
        self.llm_calls: list[dict] = []
        self.audit_events: list[tuple] = []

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
        with self._lock:
            return self._by_id.get(doc_id)

    def list(self, limit: int = 50, offset: int = 0, status: Status | None = None) -> list[Document]:
        with self._lock:
            docs = sorted(self._by_id.values(), key=lambda d: d.created_at, reverse=True)
            if status is not None:
                docs = [d for d in docs if d.status == status]
            return docs[offset:offset + limit]

    def update(self, doc: Document) -> None:
        with self._lock:
            self._by_id[doc.id] = doc

    def record_llm_calls(self, doc_id: str, calls: list[dict]) -> None:
        with self._lock:
            self.llm_calls = [c for c in self.llm_calls if c.get("doc_id") != doc_id]
            self.llm_calls += [{"doc_id": doc_id, **c} for c in calls]

    def audit(self, event: str, doc_id: str | None, actor: str | None) -> None:
        with self._lock:
            self.audit_events.append((event, doc_id, actor))

    def created_before(self, cutoff: datetime) -> list[str]:
        with self._lock:
            return [d.id for d in self._by_id.values() if d.created_at < cutoff]

    def delete(self, doc_id: str) -> None:
        with self._lock:
            if doc := self._by_id.pop(doc_id, None):
                self._id_by_hash.pop(doc.sha256, None)

    def stats(self) -> dict:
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
            "jobs_waiting": None,  # an in-memory queue has no count worth reporting
            "jobs_dead": None,
        }
