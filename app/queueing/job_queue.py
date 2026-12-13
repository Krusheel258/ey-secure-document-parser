import queue
from typing import Protocol


class JobQueue(Protocol):
    """Document ids waiting to be processed. In memory now; a Postgres table (SKIP LOCKED) at I8."""

    def enqueue(self, doc_id: str) -> None: ...
    def dequeue(self) -> str | None: ...  # blocks until a job arrives; None means the queue was closed
    def close(self) -> None: ...


class InMemoryJobQueue:
    """shortcut: lives in RAM, so queued jobs are lost on restart; I8 moves it to Postgres with re-pickup of stuck jobs."""

    def __init__(self) -> None:
        self._queue: queue.Queue[str | None] = queue.Queue()

    def enqueue(self, doc_id: str) -> None:
        self._queue.put(doc_id)

    def dequeue(self) -> str | None:
        return self._queue.get()

    def close(self) -> None:
        self._queue.put(None)  # wakes the waiting consumer and tells it to stop
