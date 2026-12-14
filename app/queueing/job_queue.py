import queue
from typing import Protocol


class JobQueue(Protocol):
    """Document ids waiting to be processed. In memory, or Postgres (SKIP LOCKED, app/storage/postgres.py)."""

    def enqueue(self, doc_id: str) -> None: ...
    def dequeue(self) -> str | None: ...  # blocks until a job arrives; None means the queue was closed
    def done(self, doc_id: str) -> None: ...  # acknowledge: until then a crashed worker's job is picked up again
    def done(self, doc_id: str) -> None:
        pass  # nothing to re-pick: a crash loses the whole in-memory queue anyway

    def close(self) -> None: ...


class InMemoryJobQueue:
    """shortcut: lives in RAM, so queued jobs are lost on restart; set DATABASE_URL for the durable Postgres queue."""

    def __init__(self) -> None:
        self._queue: queue.Queue[str | None] = queue.Queue()

    def enqueue(self, doc_id: str) -> None:
        self._queue.put(doc_id)

    def dequeue(self) -> str | None:
        return self._queue.get()

    def done(self, doc_id: str) -> None:
        pass  # nothing to re-pick: a crash loses the whole in-memory queue anyway

    def close(self) -> None:
        self._queue.put(None)  # wakes the waiting consumer and tells it to stop
