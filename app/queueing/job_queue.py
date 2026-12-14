import queue
from typing import NamedTuple, Protocol


class Job(NamedTuple):
    doc_id: str
    attempt: int  # 1 on the first try; the worker decides when to give up (retry policy is not the queue's job)


class JobQueue(Protocol):
    """Document ids waiting to be processed. In memory, or Postgres (SKIP LOCKED, app/storage/postgres.py)."""

    def enqueue(self, doc_id: str) -> None: ...
    def dequeue(self) -> Job | None: ...  # blocks until a job arrives; None means the queue was closed
    def done(self, doc_id: str) -> None: ...  # acknowledge: until then a crashed worker's job is picked up again
    def close(self) -> None: ...


class InMemoryJobQueue:
    """shortcut: lives in RAM, so queued jobs are lost on restart; set DATABASE_URL for the durable Postgres queue."""

    def __init__(self) -> None:
        self._queue: queue.Queue[str | None] = queue.Queue()

    def enqueue(self, doc_id: str) -> None:
        self._queue.put(doc_id)

    def dequeue(self) -> Job | None:
        doc_id = self._queue.get()
        if doc_id is None:
            self._queue.put(None)  # wake any other waiting worker threads on shutdown
            return None
        return Job(doc_id, 1)

    def done(self, doc_id: str) -> None:
        pass  # nothing to re-pick: a crash loses the whole in-memory queue anyway

    def close(self) -> None:
        self._queue.put(None)  # wakes the waiting consumer and tells it to stop
