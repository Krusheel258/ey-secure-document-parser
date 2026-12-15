"""``JobQueue`` on the pgmq extension: SQS-style messages inside Postgres."""

import threading

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app.storage.protocols import Job, JobQueue


class PgmqJobQueue(JobQueue):
    """One message per job; each worker thread keeps one connection that listens for new messages."""

    QUEUE = "documents"  # created in schema.sql
    CHANNEL = f"pgmq.q_{QUEUE}.INSERT"  # pgmq notifies here on every new message
    VISIBILITY_S = 600  # a message read by a crashed worker comes back after this long
    WAIT_S = 2.0  # delayed and expired messages send no notification, so look again this often

    def __init__(self, pool: ConnectionPool, url: str) -> None:
        """``url`` is for the workers' listening connections; ``schema.sql`` creates the queue."""
        self._pool, self._url = pool, url
        self._closed = threading.Event()
        self._worker = threading.local()  # .conn and .msg_id: one job at a time per worker thread

    def enqueue(self, doc_id: str) -> None:
        """Send a message for ``doc_id``."""
        with self._pool.connection() as conn:
            conn.execute("SELECT pgmq.send(%s, %s)", (self.QUEUE, Jsonb({"doc_id": doc_id})))

    def dequeue(self) -> Job | None:
        """Wait for the next message and hide it from other workers; ``None`` once closed."""
        try:
            conn = self._listening_connection()
            while not self._closed.is_set():
                row = conn.execute("SELECT * FROM pgmq.read(%s, %s, 1)", (self.QUEUE, self.VISIBILITY_S)).fetchone()
                if row:
                    self._worker.msg_id = row["msg_id"]
                    return Job(row["message"]["doc_id"], row["read_ct"])
                for _ in conn.notifies(timeout=self.WAIT_S, stop_after=1):
                    pass
        except psycopg.Error:
            self._disconnect()  # the worker backs off and calls again: reconnect then
            raise
        self._disconnect()
        return None

    def done(self, doc_id: str) -> None:
        """Delete the message this worker thread is holding."""
        with self._pool.connection() as conn:
            conn.execute("SELECT pgmq.delete(%s, %s::bigint)", (self.QUEUE, self._worker.msg_id))

    def nack(self, doc_id: str, delay_s: float = 0.0) -> None:
        """Make the message this worker thread is holding visible again after ``delay_s``."""
        with self._pool.connection() as conn:
            conn.execute("SELECT pgmq.set_vt(%s, %s::bigint, %s::integer)",
                         (self.QUEUE, self._worker.msg_id, round(max(0.0, delay_s))))

    def close(self) -> None:
        """Stop the workers; each returns within ``WAIT_S``."""
        self._closed.set()

    def _listening_connection(self) -> psycopg.Connection:
        if getattr(self._worker, "conn", None) is None:
            self._worker.conn = psycopg.connect(self._url, autocommit=True, row_factory=dict_row)
            self._worker.conn.execute(f'LISTEN "{self.CHANNEL}"')
        return self._worker.conn

    def _disconnect(self) -> None:
        if (conn := getattr(self._worker, "conn", None)) is not None:
            conn.close()
            self._worker.conn = None
