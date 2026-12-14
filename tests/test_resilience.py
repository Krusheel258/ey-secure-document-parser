"""Reliability, concurrency, retry/backoff, and extractor edge-case tests."""

import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.core.bootstrap import build_pipeline
from app.core.config import Settings
from app.domain.document import Document, Status
from app.main import create_app
from app.processing.extraction import tables
from app.processing.extraction.public_notice import extractor as notice_extractor
from app.processing.extraction.sale_deed import extractor as deed_extractor
from app.processing.llm.providers import chat_completions
from app.processing.privacy import pii
from app.processing.reading import ocr, reader
from app.processing.worker import ProcessingWorker
from app.services.document_service import DocumentService
from app.storage.crypto import generate_key
from app.storage.file_store import LocalFileStore
from app.storage.memory import InMemoryDocumentRepository, InMemoryJobQueue, InMemoryVault
from app.storage.postgres.queue import PostgresJobQueue
from synthetic.eb_bills import bescom_pdf, scanned

KEYS = {"k-rehydrate": "rehydrator", "k-view": "viewer"}


def _client(tmp_path, pipeline_fn=None, **setting_overrides):
    settings = Settings(max_upload_mb=1, storage_dir=tmp_path, api_keys=KEYS, _env_file=None, **setting_overrides)
    return TestClient(create_app(settings, pipeline=pipeline_fn), headers={"X-API-Key": "k-view"})


def test_list_retry_delete_routes_and_request_id(tmp_path):
    calls = 0

    def fail_once_then_pass(doc, content):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("transient")
        return {
            "document_type": "UNKNOWN",
            "sensitivity_level": "RESTRICTED",
            "extracted_fields": None,
            "field_confidence": {},
            "validation_errors": [],
            "warnings": [],
            "redaction_counts": {},
            "redacted_text": [],
            "processing_trace": [],
        }, {}, None

    with _client(tmp_path, pipeline_fn=fail_once_then_pass) as client:
        res = client.post("/documents", files={"file": ("b.pdf", bescom_pdf())}, headers={"X-Request-ID": "req-abc"})
        assert res.status_code == 202 and res.headers["X-Request-ID"] == "req-abc"
        doc_id = res.json()["document_id"]

        for _ in range(100):
            if client.get(f"/documents/{doc_id}").json()["status"] == "FAILED":
                break
            time.sleep(0.02)

        listed = client.get("/documents?status=FAILED").json()
        assert len(listed) == 1 and listed[0]["document_id"] == doc_id

        assert client.post(f"/documents/{doc_id}/retry").status_code == 202
        for _ in range(100):
            if client.get(f"/documents/{doc_id}").json()["status"] == "DONE":
                break
            time.sleep(0.02)

        assert client.post(f"/documents/{doc_id}/retry").status_code == 409


def test_sale_deed_and_public_notice_edge_cases():
    deed_text = (
        "SALE DEED\nDocument No.: 123/2026\n"
        "VENDOR: Ramesh Kumar, son of Venkatesan, residing at 10 Anna Nagar, Chennai\n"
        "PURCHASER: Lakshmi Devi, wife of Suresh Babu, age: 42 years, residing at 22 Velachery, Chennai\n"
        "Sale Consideration: Rs. 25,00,000/- (Rupees Twenty Five Lakh only)\n"
        "Date of Registration: 15-05-2026\nSRO: Adyar\n"
        "WITNESSES:\n1) K. Murugan\n2) S. Anitha\n"
    )
    out, _ = deed_extractor.extract(deed_text, pii.Tokens())
    fields = out["extracted_fields"]
    assert len(fields["sellers"]) == 1 and len(fields["buyers"]) == 1
    assert fields["sellers"][0]["relationship"].startswith("S/o ")
    assert fields["buyers"][0]["age"] == 42
    assert fields["registration_date"] == "15-05-2026"
    assert len(fields["witnesses"]) == 2

    notice_text = (
        "            PUBLISHED BY AUTHORITY\n"
        "            GOVERNMENT OF INDIA\n"
        "            Ministry of Power\n"
        "            NOTIFICATION\n"
        "            F. No. 11/2026-Tariff\n"
        "            Dated: 12-08-2026\n\n"
        "In supersession of Notification No. 4/2018 dated 01-01-2018, the Ministry hereby issues revised norms."
    )
    notice_out, _ = notice_extractor.extract(notice_text, pii.Tokens())
    assert notice_out["extracted_fields"]["issuing_authority"] == "GOVERNMENT OF INDIA"
    assert notice_out["extracted_fields"]["date"] == "12-08-2026"
    assert notice_out["extracted_fields"]["reference_number"] == "F. No. 11/2026-Tariff"

    street_out, _ = notice_extractor.extract(
        "PUBLIC NOTICE\nMy client intends to buy No. 22, Temple Street, Bengaluru.\nDate: 10-11-2026",
        pii.Tokens(),
    )
    assert street_out["extracted_fields"]["reference_number"] is None


def test_structured_table_truncation_cap_and_config_wiring():
    rows = "\n".join(f"item_{i},{i}" for i in range(15))
    csv = f"item,amount\n{rows}\n".encode()
    res, _ = tables.process(".csv", csv, max_inline_rows=10)
    t = res["extracted_fields"]["tables"][0]
    assert len(t["records"]) == 10 and t["truncated"] is True and t["total_rows"] == 15
    assert any("truncated" in w for w in res["warnings"])

    bound_pipeline = build_pipeline(Settings(max_inline_table_rows=4, _env_file=None))
    wired_res, _, _ = bound_pipeline(Document("t1", ".csv", "h", len(csv)), csv)
    assert len(wired_res["extracted_fields"]["tables"][0]["records"]) == 4


def test_ocr_and_llm_retry_backoff_and_limits(monkeypatch):
    pdf = scanned(bescom_pdf())
    attempts, sleeps = [], []
    orig = pymupdf.Page.get_textpage_ocr

    def flaky(self, *args, **kwargs):
        attempts.append(1)
        if len(attempts) < 2:
            raise RuntimeError("transient tesseract failure")
        return orig(self, *args, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "get_textpage_ocr", flaky)
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        words, _angle = ocr.ocr_words(doc[0], angle=0, sleep=sleeps.append)
    assert len(attempts) == 2 and sleeps == [ocr.OCR_BACKOFF_S[0]] and words

    class _FakeResp:
        def __init__(self, body: bytes):
            self._body = body

        def read(self, n=-1):
            return self._body[:n] if n >= 0 else self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    calls, http_sleeps = [], []

    def fake_open(req, timeout=60):
        calls.append(1)
        if len(calls) == 1:
            raise urllib.error.HTTPError(req.full_url, 503, "unavailable", {}, None)
        return _FakeResp(b'{"choices":[{"message":{"content":"{\\"summary\\":\\"ok\\"}"},"finish_reason":"stop"}]}')

    monkeypatch.setattr(chat_completions._OPENER, "open", fake_open)
    p = chat_completions.ChatCompletionsProvider("test", "https://example.test/v1", "k", "m", sleep=http_sleeps.append)
    reply, _ = p.complete("sys", "usr", {"type": "object"}, {})
    assert "ok" in reply and len(calls) == 2 and http_sleeps == [1]

    monkeypatch.setattr(chat_completions, "MAX_REPLY_BYTES", 10)
    monkeypatch.setattr(chat_completions._OPENER, "open", lambda req, timeout=60: _FakeResp(b"x" * 50))
    with pytest.raises(chat_completions.ProviderError, match="reply too large"):
        p.complete("sys", "usr", {"type": "object"}, {})

    handler = chat_completions._NoRedirect()
    with pytest.raises(chat_completions.ProviderError, match="redirect 302 blocked"):
        handler.redirect_request(None, None, 302, "Found", {}, "http://169.254.169.254/")


def test_upload_rollback_dedupe_and_worker_backoff(tmp_path):
    key = generate_key()
    repo = InMemoryDocumentRepository()
    files = LocalFileStore(tmp_path, key)
    vault = InMemoryVault(key, timedelta(days=1))

    class BrokenQueue(InMemoryJobQueue):
        def enqueue(self, doc_id: str) -> None:
            raise ConnectionError("broker down")

    svc = DocumentService(repo, files, BrokenQueue(), vault, max_bytes=1024 * 1024)
    with pytest.raises(ConnectionError):
        svc.upload("b.pdf", bescom_pdf())
    assert repo.list() == [] and list(tmp_path.iterdir()) == []

    # Already DONE job is skipped on redelivery without re-running pipeline.
    queue = InMemoryJobQueue()
    repo.add(Document("done-1", ".pdf", "h1", 5, status=Status.DONE, result={"ok": True}))
    called = []
    worker = ProcessingWorker(repo, files, queue, vault, lambda d, c: called.append(1) or ({}, {}, None))
    worker._process("done-1")
    assert called == []

    # Delayed nack requeues cleanly with preserved incremented attempt counter.
    queue.enqueue("q-1")
    job1 = queue.dequeue()
    assert job1 == ("q-1", 1)
    queue.nack("q-1", delay_s=0.02)
    job2 = queue.dequeue()
    assert job2 == ("q-1", 2)
    queue.done("q-1")
    queue.close()

    # Exponential backoff doubles per attempt and stays capped at MAX_BACKOFF_S.
    d1 = worker.backoff_delay(1)
    d2 = worker.backoff_delay(2)
    d5 = worker.backoff_delay(10)
    assert 1.5 <= d1 <= 2.5 and 3.0 <= d2 <= 5.0 and d5 <= worker.MAX_BACKOFF_S * 1.2


def test_concurrent_duplicate_uploads_stay_idempotent(tmp_path):
    pdf = bescom_pdf()
    with _client(tmp_path) as client:
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [
                pool.submit(client.post, "/documents", files={"file": (f"doc_{i}.pdf", pdf)})
                for i in range(6)
            ]
            ids = {f.result().json()["document_id"] for f in futures}
        assert len(ids) == 1
        assert len(client.get("/documents").json()) == 1


def test_postgres_queue_issues_notify_and_nack_backoff():
    executed = []

    class FakeResult:
        def __init__(self, row=None):
            self._row = row

        def fetchone(self):
            return self._row

    class FakeConn:
        def execute(self, sql, params=None):
            executed.append((sql, params))
            if "RETURNING doc_id, attempts" in sql:
                return FakeResult({"doc_id": "d1", "attempts": 1})
            return FakeResult(None)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class FakePool:
        def connection(self):
            return FakeConn()

    q = PostgresJobQueue(FakePool())
    q.enqueue("d1")
    assert any("pg_notify" in sql and params == (q.CHANNEL, "d1") for sql, params in executed)
    assert q.dequeue() == ("d1", 1)
    executed.clear()
    q.nack("d1", delay_s=4.0)
    assert any("available_at" in sql and params == (4.0, "d1") for sql, params in executed)
    executed.clear()
    q.nack("d1", delay_s=0.0)
    assert any("pg_notify" in sql and params == (q.CHANNEL, "d1") for sql, params in executed)


def test_phase_refinements_across_reading_tables_deed_notice_and_llm(monkeypatch):
    # Reading rejects empty PDFs before coordinate scaling.
    with pytest.raises(ValueError):
        reader.to_pdf(b"", ".pdf")

    # Structured JSON parser supports UTF-8 BOM matching _validate_content.
    bom_json = b"\xef\xbb\xbf" + b'[{"city": "Bengaluru", "amount": "100"}]'
    parsed = tables.parse(".json", bom_json)
    assert parsed["json"].iloc[0]["city"] == "Bengaluru"

    # Sale deed schema parses month-name registration dates cleanly.
    deed_out, deed_trace = deed_extractor.extract(
        "SALE DEED\nDate of Registration: 12th March, 2024\nSale Consideration: Rs. 10,00,000/-",
        pii.Tokens(),
    )
    assert deed_out["extracted_fields"]["registration_date"] == "12th March, 2024"
    assert deed_trace[-1] == {"stage": "validate", "errors": 0}

    # Public notice returns schema-validated fields and reports missing header warnings.
    notice_out, notice_trace = notice_extractor.extract("PUBLIC NOTICE\nRevised tariff schedule.", pii.Tokens())
    assert notice_out["extracted_fields"]["title"] == "PUBLIC NOTICE"
    assert "issuing_authority: not found" in notice_out["warnings"]
    assert notice_trace[-1] == {"stage": "validate", "errors": 0}

    # Malformed vendor 200 OK JSON or missing choices raises sanitized ProviderError.
    class _RawResp:
        def __init__(self, body: bytes):
            self._body = body

        def read(self, n=-1):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    p = chat_completions.ChatCompletionsProvider("test", "https://example.test/v1", "k", "m")
    monkeypatch.setattr(chat_completions._OPENER, "open", lambda req, timeout=60: _RawResp(b"not json"))
    with pytest.raises(chat_completions.ProviderError, match="invalid JSON response"):
        p.complete("sys", "usr", {"type": "object"}, {})
    monkeypatch.setattr(chat_completions._OPENER, "open", lambda req, timeout=60: _RawResp(b'{"error": "oops"}'))
    with pytest.raises(chat_completions.ProviderError, match="invalid response shape"):
        p.complete("sys", "usr", {"type": "object"}, {})


def test_retry_is_a_compare_and_set_so_two_callers_queue_once():
    from app.domain.document import Document, Status
    from app.storage.memory import InMemoryDocumentRepository

    repo = InMemoryDocumentRepository()
    doc = repo.add(Document("d1", ".pdf", "sha", 1))
    assert not repo.requeue_failed("d1")  # QUEUED, not FAILED
    doc.status = Status.FAILED
    repo.update(doc)
    assert repo.requeue_failed("d1") and not repo.requeue_failed("d1")
    assert repo.get("d1").status == Status.QUEUED
