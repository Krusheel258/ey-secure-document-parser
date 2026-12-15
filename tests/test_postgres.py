"""The Postgres stores, end to end through the API. Runs only with TEST_DATABASE_URL set (docker compose up db;
stop the app container first: its worker would take these jobs from the shared queue),
e.g. TEST_DATABASE_URL=postgresql://parser:parser@localhost:5432/parser uv run pytest -q tests/test_postgres.py"""
import base64
import os
import threading
import time
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.storage import postgres
from synthetic.eb_bills import bescom_pdf

SERVER = os.environ.get("TEST_DATABASE_URL")
TEST_DB = "parser_test"  # its own database: the tests empty every table, never the running stack's data
URL = SERVER and SERVER.rsplit("/", 1)[0] + "/" + TEST_DB
pytestmark = pytest.mark.skipif(not SERVER, reason="TEST_DATABASE_URL not set")
KEY = base64.b64encode(b"k" * 32).decode()


@pytest.fixture
def settings(tmp_path):
    with psycopg.connect(SERVER, autocommit=True) as conn:  # CREATE DATABASE can't run inside a transaction
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB,)).fetchone():
            conn.execute(f"CREATE DATABASE {TEST_DB}")  # a constant name, not input
    pool = postgres.connect(URL)
    with pool.connection() as conn:
        conn.execute("TRUNCATE documents, vault_keys, vault_ciphertexts, llm_calls, audit_events")
        conn.execute("SELECT pgmq.purge_queue('documents')")
    pool.close()
    return Settings(database_url=URL, storage_dir=tmp_path, vault_master_key=KEY, api_keys={"k": "rehydrator"})


def wait(client, doc_id):
    for _ in range(200):
        if (doc := client.get(f"/documents/{doc_id}").json())["status"] in ("DONE", "FAILED"):
            return doc
        time.sleep(0.05)
    raise AssertionError("not processed")


def test_everything_survives_a_restart(settings):
    bill = bescom_pdf()
    with TestClient(create_app(settings), headers={"X-API-Key": "k"}) as client:
        doc_id = client.post("/documents", files={"file": ("b.pdf", bill)}).json()["document_id"]
        assert wait(client, doc_id)["status"] == "DONE"
        assert client.post("/documents", files={"file": ("b.pdf", bill)}).json()["document_id"] == doc_id
    with TestClient(create_app(settings), headers={"X-API-Key": "k"}) as client:  # a new process: nothing in memory
        doc = client.get(f"/documents/{doc_id}").json()
        assert doc["status"] == "DONE" and "<PERSON_1>" in str(doc["result"])
        raw = client.get(f"/documents/{doc_id}?rehydrate=true", headers={"X-API-Key": "k"}).json()
        assert "<PERSON_1>" not in str(raw["result"])  # vault readable after restart
        stats = client.get("/metrics").json()
        assert stats["documents_by_status"] == {"DONE": 1} and stats["jobs_waiting"] == 0
        assert sum(stats["llm_calls_by_outcome"].values()) == 1  # the bill's LLM step, logged
        svc = client.app.state.document_service
        assert svc.delete_expired(timedelta(days=30), now=datetime.now(UTC) + timedelta(days=31)) == 1
        assert client.get(f"/documents/{doc_id}").status_code == 404


def test_queue_hands_each_job_to_one_worker_and_re_picks_a_dead_ones(settings):
    pool = postgres.connect(URL)
    a, b = postgres.PgmqJobQueue(pool, URL), postgres.PgmqJobQueue(pool, URL)
    a.enqueue("d1"), a.enqueue("d2")
    assert a.dequeue() == ("d1", 1) and b.dequeue() == ("d2", 1)
    a.done("d1")
    with pool.connection() as conn:  # d2's worker died and its visibility timeout ran out
        conn.execute("UPDATE pgmq.q_documents SET vt = now()")
    assert a.dequeue() == ("d2", 2)  # second attempt: the worker gives up after MAX_ATTEMPTS
    pool.close()


def test_several_workers_can_start_together_on_an_empty_database(settings):
    from concurrent.futures import ThreadPoolExecutor

    with psycopg.connect(URL, autocommit=True) as conn:
        conn.execute("DROP EXTENSION pgmq CASCADE")
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    with ThreadPoolExecutor(6) as pool:
        for opened in pool.map(lambda _: postgres.connect(URL), range(6)):
            opened.close()


def test_a_retry_queued_meanwhile_survives_done_and_nack_delays_a_job(settings):
    pool = postgres.connect(URL)
    jobs = postgres.PgmqJobQueue(pool, URL)
    jobs.enqueue("d1")
    jobs.dequeue()
    jobs.enqueue("d1")  # the user retries before the worker reports the first run as finished
    jobs.done("d1")
    assert jobs.dequeue() == ("d1", 1)
    jobs.nack("d1", delay_s=1)
    start = time.monotonic()
    assert jobs.dequeue() == ("d1", 2) and time.monotonic() - start > 0.8
    pool.close()


def test_a_waiting_worker_is_woken_by_the_notification(settings):
    pool = postgres.connect(URL)
    jobs, got = postgres.PgmqJobQueue(pool, URL), []
    jobs.WAIT_S = 30  # only the notification can wake it in time
    worker = threading.Thread(target=lambda: got.append(jobs.dequeue()))
    worker.start()
    time.sleep(0.5)
    jobs.enqueue("d1")
    worker.join(5)
    assert got == [("d1", 1)]
    pool.close()
