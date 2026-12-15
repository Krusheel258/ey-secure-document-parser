"""PostgreSQL durable job queue with ``LISTEN``/``NOTIFY`` wakeups and retry backoff."""

import logging
import os
import select
import threading
from contextlib import contextmanager
from datetime import timedelta

import psycopg
from psycopg_pool import ConnectionPool

from app.storage.protocols import Job

log = logging.getLogger(__name__)


class PostgresJobQueue:
    """Durable multi-worker ``JobQueue`` using ``FOR UPDATE SKIP LOCKED``.

    Uses Postgres ``LISTEN``/``NOTIFY`` to wake idle workers immediately on
    enqueue while retaining a periodic fallback poll for delayed retries and
    visibility-lease expiration recovery.
    """

    CHANNEL = "jobs_available"
    FALLBACK_POLL_S = 2.0
    VISIBILITY = timedelta(minutes=10)  # longer than any document takes (OCR of 50 pages < 2 min)

    def __init__(self, pool: ConnectionPool, listen_url: str | None = None) -> None:
        """Bind the queue to ``pool`` and optional dedicated ``listen_url``."""
        self._pool = pool
        self._listen_url = listen_url
        self._closed = threading.Event()
        self._cv = threading.Condition()
        self._listener: threading.Thread | None = None
        self._wake_r: int | None = None
        self._wake_w: int | None = None

    def enqueue(self, doc_id: str) -> None:
        """Insert or reset a queued job for ``doc_id`` and notify listeners."""
        with self._pool.connection() as conn:
            conn.execute(
                "INSERT INTO jobs (doc_id) VALUES (%s) "
                "ON CONFLICT (doc_id) DO UPDATE "
                "SET claimed_at = NULL, available_at = now(), attempts = 0",
                (doc_id,),
            )
            conn.execute("SELECT pg_notify(%s, %s)", (self.CHANNEL, doc_id))

    def dequeue(self) -> Job | None:
        """Block until a ready job is claimed via ``SKIP LOCKED`` or closed."""
        while not self._closed.is_set():
            if job := self._claim():
                return job
            self._ensure_listener()
            wait_s = self._next_wait()
            with self._cv:
                if self._closed.is_set():
                    return None
                self._cv.wait(timeout=wait_s)
        return None

    def done(self, doc_id: str) -> None:
        """Delete the completed job row for ``doc_id``, unless a retry has queued it again meanwhile."""
        with self._pool.connection() as conn:
            conn.execute("DELETE FROM jobs WHERE doc_id = %s AND claimed_at IS NOT NULL", (doc_id,))

    def nack(self, doc_id: str, delay_s: float = 0.0) -> None:
        """Release a lease so ``doc_id`` becomes eligible again after ``delay_s``."""
        delay = max(0.0, delay_s)
        with self._pool.connection() as conn:
            conn.execute(
                "UPDATE jobs SET claimed_at = NULL, "
                "available_at = now() + make_interval(secs => %s) "
                "WHERE doc_id = %s",
                (delay, doc_id),
            )
            if delay == 0:
                conn.execute("SELECT pg_notify(%s, %s)", (self.CHANNEL, doc_id))

    def close(self) -> None:
        """Wake sleeping workers and stop the ``LISTEN`` background thread."""
        self._closed.set()
        if self._wake_w is not None:
            try:
                os.write(self._wake_w, b"\x01")
            except OSError:
                pass
        with self._cv:
            self._cv.notify_all()
        if self._listener is not None and self._listener.is_alive():
            self._listener.join(timeout=2.0)
        for fd in (self._wake_r, self._wake_w):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        self._wake_r = self._wake_w = None

    def _claim(self) -> Job | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                "UPDATE jobs SET claimed_at = now(), attempts = attempts + 1 WHERE doc_id = ("
                " SELECT doc_id FROM jobs "
                " WHERE available_at <= now() AND (claimed_at IS NULL OR claimed_at < now() - %s)"
                " ORDER BY available_at, enqueued_at FOR UPDATE SKIP LOCKED LIMIT 1"
                ") RETURNING doc_id, attempts",
                (self.VISIBILITY,),
            ).fetchone()
        return Job(row["doc_id"], row["attempts"]) if row else None

    def _next_wait(self) -> float:
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT EXTRACT(EPOCH FROM (min(available_at) - now())) AS delay "
                "FROM jobs WHERE claimed_at IS NULL AND available_at > now()"
            ).fetchone()
        delay = row["delay"] if row else None
        if delay is None:
            return self.FALLBACK_POLL_S
        return min(self.FALLBACK_POLL_S, max(0.05, float(delay)))

    def _ensure_listener(self) -> None:
        with self._cv:
            if self._listener is not None or self._closed.is_set():
                return
            self._wake_r, self._wake_w = os.pipe()
            self._listener = threading.Thread(target=self._listen_loop, name="pg-job-listener", daemon=True)
            self._listener.start()

    @contextmanager
    def _listen_connection(self):
        if self._listen_url:
            with psycopg.connect(self._listen_url, autocommit=True) as conn:
                yield conn
            return
        with self._pool.connection() as conn:
            prev = conn.autocommit
            conn.autocommit = True
            try:
                yield conn
            finally:
                try:
                    conn.execute("UNLISTEN *")
                except psycopg.Error:
                    pass
                conn.autocommit = prev

    def _listen_loop(self) -> None:
        while not self._closed.is_set():
            try:
                with self._listen_connection() as conn:
                    conn.execute(f"LISTEN {self.CHANNEL}")
                    # Wake waiters once LISTEN is armed to close any startup enqueue race.
                    with self._cv:
                        self._cv.notify_all()
                    while not self._closed.is_set():
                        readable, _, _ = select.select([conn.fileno(), self._wake_r], [], [], self.FALLBACK_POLL_S)
                        if self._closed.is_set():
                            return
                        if conn.fileno() in readable:
                            list(conn.notifies(timeout=0))
                        with self._cv:
                            self._cv.notify_all()
            except Exception as e:  # noqa: BLE001 Reconnect after transient DB interruptions.
                if self._closed.is_set():
                    return
                log.warning("job listener error, reconnecting: %s", type(e).__name__)
                self._closed.wait(0.5)
