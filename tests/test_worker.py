"""The worker loop on its own, driven by a scripted queue: no threads, no sleeps."""
from datetime import timedelta

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.domain.document import Document, Status
from app.processing.worker import ProcessingWorker
from app.storage.file_store import LocalFileStore
from app.storage.memory import InMemoryDocumentRepository, InMemoryVault
from app.storage.protocols import Job


class ScriptedQueue:
    def __init__(self, *jobs):
        self.jobs, self.acked, self.nacked = list(jobs), [], []

    def dequeue(self):
        return self.jobs.pop(0) if self.jobs else None

    def done(self, doc_id):
        self.acked.append(doc_id)

    def nack(self, doc_id, delay_s=0.0):
        self.nacked.append((doc_id, delay_s))

    def enqueue(self, doc_id): ...
    def close(self): ...


def worker_for(tmp_path, queue, pipeline=lambda doc, content: ({"ok": True}, {}, None)):
    key = AESGCM.generate_key(bit_length=256)
    repo, files = InMemoryDocumentRepository(), LocalFileStore(tmp_path, key)
    repo.add(Document("d1", ".pdf", "h", 3))
    files.put("d1", b"pdf")
    worker = ProcessingWorker(repo, files, queue, InMemoryVault(key, timedelta(days=1)), pipeline)
    worker.BACKOFF_S = 0
    return worker, repo


def test_a_database_error_does_not_kill_the_worker_and_the_job_is_not_acked(tmp_path):
    queue = ScriptedQueue(Job("d1", 1), Job("d1", 2))  # the Postgres queue re-delivers an un-acked job
    worker, repo = worker_for(tmp_path, queue)
    real_update, calls = repo.update, []

    def update_fails_once(doc):
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError()  # the database drops mid-job
        real_update(doc)

    repo.update = update_fails_once
    worker._run()  # returns only when the queue is empty: it survived the error
    assert repo.get("d1").status == Status.DONE
    assert queue.acked == ["d1"]  # acked once, after the attempt that worked


def test_a_job_past_its_attempts_ends_failed_instead_of_looping(tmp_path):
    queue = ScriptedQueue(Job("d1", ProcessingWorker.MAX_ATTEMPTS + 1))
    ran = []
    worker, repo = worker_for(tmp_path, queue, pipeline=lambda doc, content: ran.append(1))
    worker._run()
    doc = repo.get("d1")
    assert (doc.status, doc.error, ran, queue.acked) == (Status.FAILED, "TooManyAttempts", [], ["d1"])


def test_a_bad_document_is_a_final_failure_not_a_retry(tmp_path):
    def corrupt(doc, content):
        raise ValueError("Ramesh Kumar")  # document text must not reach the stored error
    queue = ScriptedQueue(Job("d1", 1))
    worker, repo = worker_for(tmp_path, queue, pipeline=corrupt)
    worker._run()
    assert (repo.get("d1").status, repo.get("d1").error, queue.acked) == (Status.FAILED, "ValueError", ["d1"])


def test_a_blocked_llm_step_is_not_saved_as_an_llm_call(tmp_path):
    blocked = {"stage": "llm", "outcome": "blocked_expected_pii_missing", "missing": ["PERSON"], "llm_used": False}
    made = {"stage": "llm", "step": "eb-bill-fill", "outcome": "ok", "provider": "mock"}
    queue = ScriptedQueue(Job("d1", 1))
    worker, repo = worker_for(tmp_path, queue, pipeline=lambda doc, content: (
        {"processing_trace": [blocked, made]}, {}, None))
    worker._run()
    assert repo.get("d1").status == Status.DONE  # Postgres rejected the blocked step (step is NOT NULL)
    assert [c["step"] for c in repo.llm_calls] == ["eb-bill-fill"]
