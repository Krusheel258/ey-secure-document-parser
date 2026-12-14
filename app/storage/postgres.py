"""PostgreSQL implementations of ``DocumentRepository``, ``Vault``, and ``JobQueue``."""

import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app.domain.document import Document, Status
from app.storage.job_queue import Job
from app.storage.vault import AESGCM, seal, unseal

SCHEMA = Path(__file__).with_name("schema.sql")
LLM_COLUMNS = ["step", "version", "provider", "model", "sensitivity", "route", "outcome", "prompt_sha256",
               "input_tokens", "output_tokens", "latency_ms"]


def connect(url: str) -> ConnectionPool:
    """Open a pooled Postgres connection and apply idempotent DDL initialization."""
    pool = ConnectionPool(url, min_size=1, max_size=8, kwargs={"row_factory": dict_row}, open=True)
    with pool.connection() as conn:
        conn.execute(SCHEMA.read_text())
    return pool


class PostgresDocumentRepository:
    """Postgres-backed ``DocumentRepository`` storing records, LLM logs, and audit events."""

    def __init__(self, pool: ConnectionPool) -> None:
        """Bind the repository to a shared ``psycopg_pool.ConnectionPool``."""
        self._pool = pool

    def add(self, doc: Document) -> Document:
        """Insert ``doc`` idempotently; conflicts on SHA-256 return the existing row."""
        with self._pool.connection() as conn:
            row = conn.execute(
                "INSERT INTO documents (id, file_type, sha256, size_bytes, status, created_at)"
                " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (sha256) DO NOTHING RETURNING id",
                (doc.id, doc.file_type, doc.sha256, doc.size_bytes, doc.status, doc.created_at)).fetchone()
            if row:
                return doc
            return _document(conn.execute("SELECT * FROM documents WHERE sha256 = %s", (doc.sha256,)).fetchone())

    def get(self, doc_id: str) -> Document | None:
        """Fetch a single document row by ID."""
        with self._pool.connection() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id = %s", (doc_id,)).fetchone()
        return _document(row) if row else None

    def list(self, limit: int = 50, offset: int = 0, status: Status | None = None) -> list[Document]:
        """List documents newest-first, optionally filtered by status."""
        with self._pool.connection() as conn:
            if status is not None:
                rows = conn.execute(
                    "SELECT * FROM documents WHERE status = %s ORDER BY created_at DESC LIMIT %s OFFSET %s",
                    (status, limit, offset),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM documents ORDER BY created_at DESC LIMIT %s OFFSET %s",
                    (limit, offset),
                ).fetchall()
        return [_document(r) for r in rows]

    def update(self, doc: Document) -> None:
        """Persist updated document status, result JSONB, and error string."""
        with self._pool.connection() as conn:
            conn.execute("UPDATE documents SET status = %s, result = %s, error = %s WHERE id = %s",
                         (doc.status, Jsonb(doc.result) if doc.result is not None else None, doc.error, doc.id))

    def record_llm_calls(self, doc_id: str, calls: list[dict]) -> None:
        """Atomically replace LLM telemetry rows for ``doc_id``."""
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            # Replace telemetry on retry so stale failed-run rows do not accumulate.
            cur.execute("DELETE FROM llm_calls WHERE doc_id = %s", (doc_id,))
            if calls:
                cols = ", ".join(LLM_COLUMNS)
                placeholders = ", ".join(["%s"] * len(LLM_COLUMNS))
                # LLM_COLUMNS is a module constant, not user input.
                cur.executemany(  # noqa: S608
                    f"INSERT INTO llm_calls (doc_id, {cols}) VALUES (%s, {placeholders})",
                    [(doc_id, *(c.get(k) for k in LLM_COLUMNS)) for c in calls],
                )

    def audit(self, event: str, doc_id: str | None, actor: str | None) -> None:
        """Insert a persistent audit trail row."""
        with self._pool.connection() as conn:
            conn.execute("INSERT INTO audit_events (event, doc_id, actor) VALUES (%s, %s, %s)", (event, doc_id, actor))

    def created_before(self, cutoff: datetime) -> list[str]:
        """Return IDs of documents created prior to ``cutoff``."""
        with self._pool.connection() as conn:
            return [r["id"] for r in conn.execute("SELECT id FROM documents WHERE created_at < %s", (cutoff,))]

    def delete(self, doc_id: str) -> None:
        """Delete a document record and any pending job entry in one transaction."""
        with self._pool.connection() as conn, conn.transaction():
            conn.execute("DELETE FROM documents WHERE id = %s", (doc_id,))
            conn.execute("DELETE FROM jobs WHERE doc_id = %s", (doc_id,))

    def stats(self) -> dict:
        """Return aggregated document, redaction, LLM, and queue metrics."""
        with self._pool.connection() as conn:
            def q(sql: str) -> dict:
                return {r["k"]: r["n"] for r in conn.execute(sql)}

            redactions = {
                r["k"]: int(r["n"])
                for r in conn.execute(
                    "SELECT e.key AS k, sum(e.value::bigint) AS n "
                    "FROM documents d, jsonb_each_text(d.result->'redaction_counts') AS e "
                    "WHERE d.result IS NOT NULL AND d.result ? 'redaction_counts' "
                    "GROUP BY 1"
                )
            }
            return {
                "documents_by_status": q("SELECT status AS k, count(*) AS n FROM documents GROUP BY 1"),
                "documents_by_type": q("SELECT result->>'document_type' AS k, count(*) AS n FROM documents"
                                       " WHERE result IS NOT NULL GROUP BY 1"),
                "documents_by_sensitivity": q("SELECT result->>'sensitivity_level' AS k, count(*) AS n FROM documents"
                                              " WHERE result IS NOT NULL GROUP BY 1"),
                "redaction_counts": redactions,
                "llm_calls_by_outcome": q("SELECT outcome AS k, count(*) AS n FROM llm_calls GROUP BY 1"),
                "jobs_waiting": conn.execute("SELECT count(*) AS n FROM jobs WHERE claimed_at IS NULL").fetchone()["n"],
                "jobs_dead": conn.execute("SELECT count(*) AS n FROM documents WHERE status = %s",
                                          (Status.FAILED,)).fetchone()["n"],
            }


def _document(row: dict) -> Document:
    return Document(id=row["id"], file_type=row["file_type"], sha256=row["sha256"], size_bytes=row["size_bytes"],
                    status=Status(row["status"]), result=row["result"], error=row["error"],
                    created_at=row["created_at"])


class PostgresVault:
    """Postgres-backed envelope-encrypted ``Vault`` separating keys and ciphertexts."""

    def __init__(self, pool: ConnectionPool, master_key: bytes, retention: timedelta) -> None:
        """Bind the vault to ``pool`` with a derived AES-256 key and retention TTL."""
        self._pool, self._master, self._retention = pool, AESGCM(master_key), retention

    def put(self, doc_id: str, originals: dict[str, str]) -> None:
        """Encrypt token mappings with a fresh DEK and store wrapped key + ciphertext."""
        data_key = AESGCM.generate_key(bit_length=256)
        blob = seal(AESGCM(data_key), json.dumps(originals).encode(), doc_id)
        wrapped = seal(self._master, data_key, doc_id)
        with self._pool.connection() as conn, conn.transaction():
            conn.execute("INSERT INTO vault_ciphertexts VALUES (%s, %s) ON CONFLICT (doc_id) DO UPDATE"
                         " SET ciphertext = EXCLUDED.ciphertext", (doc_id, blob))
            conn.execute("INSERT INTO vault_keys VALUES (%s, %s, %s) ON CONFLICT (doc_id) DO UPDATE"
                         " SET wrapped_key = EXCLUDED.wrapped_key, expires_at = EXCLUDED.expires_at",
                         (doc_id, wrapped, datetime.now(UTC) + self._retention))

    def get(self, doc_id: str) -> dict[str, str] | None:
        """Fetch and decrypt token mappings, deleting and returning ``None`` if expired."""
        with self._pool.connection() as conn:
            row = conn.execute("SELECT k.wrapped_key, k.expires_at, c.ciphertext FROM vault_keys k"
                               " JOIN vault_ciphertexts c USING (doc_id) WHERE doc_id = %s", (doc_id,)).fetchone()
        if row is None or row["expires_at"] <= datetime.now(UTC):
            self.delete(doc_id)
            return None
        data_key = unseal(self._master, row["wrapped_key"], doc_id)
        return json.loads(unseal(AESGCM(data_key), row["ciphertext"], doc_id))

    def delete(self, doc_id: str) -> None:
        """Delete wrapped key and ciphertext rows for ``doc_id``."""
        with self._pool.connection() as conn, conn.transaction():
            conn.execute("DELETE FROM vault_keys WHERE doc_id = %s", (doc_id,))
            conn.execute("DELETE FROM vault_ciphertexts WHERE doc_id = %s", (doc_id,))

    def purge_expired(self, now: datetime | None = None) -> int:
        """Delete expired vault keys and their associated ciphertexts."""
        cutoff = now or datetime.now(UTC)
        with self._pool.connection() as conn, conn.transaction():
            rows = conn.execute("DELETE FROM vault_keys WHERE expires_at <= %s RETURNING doc_id", (cutoff,)).fetchall()
            if rows:
                ids = [r["doc_id"] for r in rows]
                conn.execute("DELETE FROM vault_ciphertexts WHERE doc_id = ANY(%s)", (ids,))
            return len(rows)


class PostgresJobQueue:
    """Durable multi-worker ``JobQueue`` using ``FOR UPDATE SKIP LOCKED`` leasing."""

    POLL_S = 0.5
    VISIBILITY = timedelta(minutes=10)

    def __init__(self, pool: ConnectionPool) -> None:
        """Bind the queue to ``pool``."""
        self._pool, self._closed = pool, threading.Event()

    def enqueue(self, doc_id: str) -> None:
        """Insert or reset a queued job for ``doc_id``."""
        with self._pool.connection() as conn:
            conn.execute("INSERT INTO jobs (doc_id) VALUES (%s) ON CONFLICT (doc_id) DO UPDATE"
                         " SET claimed_at = NULL, attempts = 0", (doc_id,))

    def dequeue(self) -> Job | None:
        """Poll until claiming an available or visibility-expired job, or closed."""
        while not self._closed.is_set():
            with self._pool.connection() as conn:
                row = conn.execute(
                    "UPDATE jobs SET claimed_at = now(), attempts = attempts + 1 WHERE doc_id = ("
                    " SELECT doc_id FROM jobs WHERE claimed_at IS NULL OR claimed_at < now() - %s"
                    " ORDER BY enqueued_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING doc_id, attempts",
                    (self.VISIBILITY,)).fetchone()
            if row:
                return Job(row["doc_id"], row["attempts"])
            self._closed.wait(self.POLL_S)
        return None

    def done(self, doc_id: str) -> None:
        """Remove the completed job row for ``doc_id``."""
        with self._pool.connection() as conn:
            conn.execute("DELETE FROM jobs WHERE doc_id = %s", (doc_id,))

    def close(self) -> None:
        """Signal dequeue loops to exit."""
        self._closed.set()
