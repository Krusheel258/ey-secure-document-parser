"""Thread-safe in-memory implementations of repository, vault, and job queue."""

import json
import queue
import threading
from collections import Counter
from datetime import UTC, datetime, timedelta

from app.domain.document import Document, Status
from app.storage.crypto import AESGCM, generate_key, seal, unseal
from app.storage.protocols import DocumentRepository, Job, JobQueue, Vault


class InMemoryDocumentRepository(DocumentRepository):
    """Thread-safe in-memory ``DocumentRepository`` for local runs and tests."""

    def __init__(self) -> None:
        """Initialize empty stores and synchronization lock."""
        self._by_id: dict[str, Document] = {}
        self._id_by_hash: dict[str, str] = {}
        self._lock = threading.Lock()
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

    def requeue_failed(self, doc_id: str) -> bool:
        """Move a FAILED document back to QUEUED under the store lock."""
        with self._lock:
            doc = self._by_id.get(doc_id)
            if doc is None or doc.status != Status.FAILED:
                return False
            doc.status, doc.error = Status.QUEUED, None
            return True

    def record_llm_calls(self, doc_id: str, calls: list[dict]) -> None:
        """Replace prior LLM call records for ``doc_id`` with ``calls``."""
        if missing := [c for c in calls if not (c.get("step") and c.get("outcome"))]:
            raise ValueError(f"llm call record without step/outcome (NOT NULL in Postgres): {missing}")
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


class InMemoryVault(Vault):
    """Thread-safe envelope-encrypted in-memory ``Vault`` for dev and tests."""

    def __init__(self, master_key: bytes, retention: timedelta) -> None:
        """Initialize the vault with an AES-256 master key and retention TTL."""
        self._master = AESGCM(master_key)
        self._retention = retention
        self._keys: dict[str, tuple[bytes, datetime]] = {}
        self._ciphertexts: dict[str, bytes] = {}
        self._lock = threading.Lock()

    def put(self, doc_id: str, originals: dict[str, str]) -> None:
        """Encrypt ``originals`` with a fresh per-document DEK wrapped by ``master_key``."""
        data_key = generate_key()
        ciphertext = seal(AESGCM(data_key), json.dumps(originals).encode(), doc_id)
        wrapped = seal(self._master, data_key, doc_id)
        with self._lock:
            self._ciphertexts[doc_id] = ciphertext
            self._keys[doc_id] = (wrapped, datetime.now(UTC) + self._retention)

    def get(self, doc_id: str) -> dict[str, str] | None:
        """Unwrap DEK and decrypt token mappings, returning ``None`` if expired."""
        with self._lock:
            wrapped, expires_at = self._keys.get(doc_id, (None, None))
            if wrapped is None or expires_at <= datetime.now(UTC):
                self._keys.pop(doc_id, None)
                return None
            ciphertext = self._ciphertexts[doc_id]
        data_key = unseal(self._master, wrapped, doc_id)
        return json.loads(unseal(AESGCM(data_key), ciphertext, doc_id))

    def delete(self, doc_id: str) -> None:
        """Drop the wrapped data key so remaining ciphertext is unrecoverable."""
        with self._lock:
            self._keys.pop(doc_id, None)

    def purge_expired(self, now: datetime | None = None) -> int:
        """Evict all entries whose expiration precedes ``now``."""
        cutoff = now or datetime.now(UTC)
        with self._lock:
            expired = [doc_id for doc_id, (_, exp) in self._keys.items() if exp <= cutoff]
            for doc_id in expired:
                self._keys.pop(doc_id, None)
                self._ciphertexts.pop(doc_id, None)
            return len(expired)


class InMemoryJobQueue(JobQueue):
    """Thread-safe, process-local ``JobQueue`` backed by ``queue.Queue``."""

    def __init__(self) -> None:
        """Initialize an empty in-memory job queue."""
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._attempts: dict[str, int] = {}
        self._timers: list[threading.Timer] = []
        self._lock = threading.Lock()
        self._closed = False

    def enqueue(self, doc_id: str) -> None:
        """Schedule ``doc_id`` with a fresh attempt count."""
        with self._lock:
            if self._closed:
                return
            self._attempts[doc_id] = 0
        self._queue.put(doc_id)

    def dequeue(self) -> Job | None:
        """Return the next ``Job``, blocking until available or closed."""
        doc_id = self._queue.get()
        if doc_id is None:
            # Propagate the sentinel so all blocked worker threads wake on shutdown.
            self._queue.put(None)
            return None
        with self._lock:
            attempt = self._attempts.get(doc_id, 0) + 1
            self._attempts[doc_id] = attempt
        return Job(doc_id, attempt)

    def done(self, doc_id: str) -> None:
        """Clear attempt tracking for completed ``doc_id``."""
        with self._lock:
            self._attempts.pop(doc_id, None)

    def nack(self, doc_id: str, delay_s: float = 0.0) -> None:
        """Release ``doc_id`` for retry after ``delay_s`` seconds."""
        def _repush() -> None:
            with self._lock:
                if self._closed or doc_id not in self._attempts:
                    return
            self._queue.put(doc_id)

        if delay_s <= 0:
            _repush()
            return
        timer = threading.Timer(delay_s, _repush)
        timer.daemon = True
        with self._lock:
            if self._closed:
                return
            self._timers.append(timer)
        timer.start()

    def close(self) -> None:
        """Cancel pending retry timers and wake all blocked consumers."""
        with self._lock:
            self._closed = True
            timers, self._timers = self._timers, []
        for timer in timers:
            timer.cancel()
        self._queue.put(None)
