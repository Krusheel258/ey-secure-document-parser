"""PostgreSQL implementation of ``DocumentRepository``."""

from datetime import datetime

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app.domain.document import Document, Status
from app.storage.protocols import DocumentRepository

LLM_COLUMNS = [
    "step", "version", "provider", "model", "sensitivity",
    "route", "outcome", "prompt_sha256", "input_tokens", "output_tokens", "latency_ms",
]


class PostgresDocumentRepository(DocumentRepository):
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
                (doc.id, doc.file_type, doc.sha256, doc.size_bytes, doc.status, doc.created_at),
            ).fetchone()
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
            conn.execute(
                "UPDATE documents SET status = %s, result = %s, error = %s WHERE id = %s",
                (doc.status, Jsonb(doc.result) if doc.result is not None else None, doc.error, doc.id),
            )

    def requeue_failed(self, doc_id: str) -> bool:
        """Conditional UPDATE: only a row still FAILED flips to QUEUED."""
        with self._pool.connection() as conn:
            cur = conn.execute(
                "UPDATE documents SET status = %s, error = NULL WHERE id = %s AND status = %s",
                (Status.QUEUED, doc_id, Status.FAILED),
            )
            return cur.rowcount == 1

    def record_llm_calls(self, doc_id: str, calls: list[dict]) -> None:
        """Atomically replace LLM telemetry rows for ``doc_id``."""
        with self._pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            # Replace telemetry on retry so stale failed-run rows do not accumulate.
            cur.execute("DELETE FROM llm_calls WHERE doc_id = %s", (doc_id,))
            if calls:
                cols = ", ".join(LLM_COLUMNS)
                placeholders = ", ".join(["%s"] * len(LLM_COLUMNS))
                # LLM_COLUMNS is a module constant, not user input.
                cur.executemany(
                    f"INSERT INTO llm_calls (doc_id, {cols}, trace) VALUES (%s, {placeholders}, %s)",
                    [(doc_id, *(c.get(k) for k in LLM_COLUMNS), Jsonb(c)) for c in calls],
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
        """Delete a document record; a worker skips any message still queued for it."""
        with self._pool.connection() as conn:
            conn.execute("DELETE FROM documents WHERE id = %s", (doc_id,))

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
                "documents_by_type": q(
                    "SELECT result->>'document_type' AS k, count(*) AS n FROM documents"
                    " WHERE result IS NOT NULL GROUP BY 1"
                ),
                "documents_by_sensitivity": q(
                    "SELECT result->>'sensitivity_level' AS k, count(*) AS n FROM documents"
                    " WHERE result IS NOT NULL GROUP BY 1"
                ),
                "redaction_counts": redactions,
                "llm_calls_by_outcome": q("SELECT outcome AS k, count(*) AS n FROM llm_calls GROUP BY 1"),
                "jobs_waiting": conn.execute(
                    "SELECT queue_visible_length AS n FROM pgmq.metrics('documents')"
                ).fetchone()["n"],
                "jobs_dead": conn.execute(
                    "SELECT count(*) AS n FROM documents WHERE status = %s",
                    (Status.FAILED,),
                ).fetchone()["n"],
            }


def _document(row: dict) -> Document:
    return Document(
        id=row["id"],
        file_type=row["file_type"],
        sha256=row["sha256"],
        size_bytes=row["size_bytes"],
        status=Status(row["status"]),
        result=row["result"],
        error=row["error"],
        created_at=row["created_at"],
    )
