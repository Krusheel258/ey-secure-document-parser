"""Job queue abstraction and in-memory queue implementation."""

import queue
from typing import NamedTuple, Protocol


class Job(NamedTuple):
    """A single document processing job dequeued by a worker.

    Attributes:
        doc_id: Unique document identifier to process.
        attempt: 1-based delivery attempt counter; retry limits are enforced by
            the worker rather than the queue.
    """

    doc_id: str
    attempt: int


class JobQueue(Protocol):
    """Queue of document IDs awaiting background processing.

    Implementations include ``InMemoryJobQueue`` for local development/tests and
    ``PostgresJobQueue`` (``FOR UPDATE SKIP LOCKED``) for durable multi-worker
    deployments.
    """

    def enqueue(self, doc_id: str) -> None:
        """Schedule a document for processing.

        Args:
            doc_id: Unique document identifier.
        """
        ...

    def dequeue(self) -> Job | None:
        """Block until the next job is available or the queue is closed.

        Returns:
            The next ``Job`` to process, or ``None`` once ``close()`` has been
            called and workers should shut down.
        """
        ...

    def done(self, doc_id: str) -> None:
        """Acknowledge completion so a crashed worker's lease is not retried.

        Args:
            doc_id: Identifier of the completed document.
        """
        ...

    def close(self) -> None:
        """Signal waiting consumers to stop draining the queue."""
        ...


class InMemoryJobQueue:
    """Thread-safe, process-local ``JobQueue`` backed by ``queue.Queue``.

    Queued jobs live only in memory and are lost on restart; configure
    ``DATABASE_URL`` to use the durable ``PostgresJobQueue``.
    """

    def __init__(self) -> None:
        """Initialize an empty in-memory job queue."""
        self._queue: queue.Queue[str | None] = queue.Queue()

    def enqueue(self, doc_id: str) -> None:
        """Add ``doc_id`` to the queue."""
        self._queue.put(doc_id)

    def dequeue(self) -> Job | None:
        """Return the next ``Job``, blocking until available or closed."""
        doc_id = self._queue.get()
        if doc_id is None:
            # Propagate the sentinel so all blocked worker threads wake on shutdown.
            self._queue.put(None)
            return None
        return Job(doc_id, 1)

    def done(self, doc_id: str) -> None:
        """No-op acknowledgement for the volatile in-memory queue."""
        pass

    def close(self) -> None:
        """Push a shutdown sentinel so blocked consumers exit."""
        self._queue.put(None)
