"""Extensive security, concurrency, fault-injection, and adversarial input tests."""
import io
import time
import urllib.error
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.domain.document import Document, Status
from app.main import create_app
from app.processing import pipeline
from app.processing.extraction import tables
from app.processing.llm.providers import chat_completions
from app.processing.reading import docx
from app.processing.worker import ProcessingWorker
from app.queueing.job_queue import InMemoryJobQueue
from app.services.document_service import DocumentService
from app.storage.document_repository import InMemoryDocumentRepository
from app.storage.file_store import LocalFileStore
from app.storage.vault import AESGCM, InMemoryVault
from datetime import timedelta
from synthetic.eb_bills import bescom_pdf

KEYS = {"k-rehydrate": "rehydrator", "k-view": "viewer", "": "admin"}


def _client(tmp_path, **setting_overrides):
    settings = Settings(
        max_upload_mb=1,
        storage_dir=tmp_path,
        api_keys=KEYS,
        _env_file=None,
        **setting_overrides,
    )
    return TestClient(create_app(settings), headers={"X-API-Key": "k-view"}, raise_server_exceptions=False)


def test_empty_key_in_config_never_authenticates_anonymous_caller(tmp_path):
    with _client(tmp_path) as client:
        assert client.get("/documents").status_code == 200
        assert client.get("/documents", headers={"X-API-Key": ""}).status_code == 401


def test_malformed_document_ids_and_content_length_rejected_safely(tmp_path):
    with _client(tmp_path) as client:
        assert client.get("/documents/..%2Fetc%2Fpasswd").status_code == 404
        assert client.get("/documents/bad%0d%0aheader").status_code == 404
        assert client.get("/documents/invalid$id").status_code == 404
        bad_cl = client.post("/documents", content=b"x", headers={"Content-Length": "not-a-number"})
        assert bad_cl.status_code == 400


def test_disable_docs_hides_openapi_and_swagger_in_prod(tmp_path):
    with _client(tmp_path, disable_docs=True) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/health").status_code == 200


def test_unhandled_exception_returns_sanitized_500_without_pii_leak(tmp_path):
    with _client(tmp_path) as client:
        def boom(*_args, **_kwargs):
            raise RuntimeError("SECRET PII Ramesh Kumar 9999 4105 7058")

        client.app.state.document_service.list_documents = boom
        res = client.get("/documents")
        assert res.status_code == 500
        assert res.json() == {"detail": "Internal server error"}
        assert "Ramesh" not in res.text and "9999" not in res.text


def test_docx_bounded_read_stops_zip_bomb_even_with_lying_header(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", b"<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'><w:body><w:p><w:t>" + b"A" * 2048 + b"</w:t></w:p></w:body></w:document>")
    monkeypatch.setattr(docx, "MAX_XML_BYTES", 512)
    with pytest.raises(docx.BadDocx, match="too large"):
        docx.paragraphs(buf.getvalue())


def test_xlsx_zip_budget_and_bad_structured_files_fail_cleanly(monkeypatch):
    import pandas as pd

    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as w:
        pd.DataFrame({"a": ["x" * 200] * 10}).to_excel(w, index=False)
    monkeypatch.setattr(tables, "MAX_XLSX_UNCOMPRESSED_BYTES", 100)
    with pytest.raises(tables.BadStructuredFile, match="XlsxTooLarge"):
        tables.parse(".xlsx", buf.getvalue())
    with pytest.raises(tables.BadStructuredFile):
        tables.parse(".json", b"{bad json")


def test_llm_provider_blocks_redirects_caps_payload_and_retries(monkeypatch):
    class _FakeResp:
        def __init__(self, body: bytes):
            self._body = body

        def read(self, n=-1):
            return self._body[:n] if n >= 0 else self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    calls, sleeps = [], []

    def fake_open(req, timeout=60):
        calls.append(1)
        if len(calls) == 1:
            raise urllib.error.HTTPError(req.full_url, 503, "unavailable", {}, None)
        return _FakeResp(b'{"choices":[{"message":{"content":"{\\"summary\\":\\"ok\\"}"},"finish_reason":"stop"}]}')

    monkeypatch.setattr(chat_completions._OPENER, "open", fake_open)
    p = chat_completions.ChatCompletionsProvider("test", "https://example.test/v1", "k", "m", sleep=sleeps.append)
    reply, _ = p.complete("sys", "usr", {"type": "object"}, {})
    assert "ok" in reply and len(calls) == 2 and sleeps == [1]

    # Oversized reply (> MAX_REPLY_BYTES) fails closed
    monkeypatch.setattr(chat_completions, "MAX_REPLY_BYTES", 10)
    monkeypatch.setattr(chat_completions._OPENER, "open", lambda req, timeout=60: _FakeResp(b"x" * 50))
    with pytest.raises(chat_completions.ProviderError, match="reply too large"):
        p.complete("sys", "usr", {"type": "object"}, {})

    # Redirect handler explicitly rejects HTTP redirects
    handler = chat_completions._NoRedirect()
    with pytest.raises(chat_completions.ProviderError, match="redirect 302 blocked"):
        handler.redirect_request(None, None, 302, "Found", {}, "http://169.254.169.254/")


def test_upload_rolls_back_record_and_file_when_enqueue_fails(tmp_path):
    key = AESGCM.generate_key(bit_length=256)
    repo = InMemoryDocumentRepository()
    files = LocalFileStore(tmp_path, key)
    vault = InMemoryVault(key, timedelta(days=1))

    class BrokenQueue(InMemoryJobQueue):
        def enqueue(self, doc_id: str) -> None:
            raise ConnectionError("broker down")

    svc = DocumentService(repo, files, BrokenQueue(), vault, max_bytes=1024 * 1024)
    with pytest.raises(ConnectionError):
        svc.upload("b.pdf", bescom_pdf())
    assert repo.list() == []
    assert list(tmp_path.iterdir()) == []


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


def test_worker_skips_already_done_job_on_redelivery(tmp_path):
    key = AESGCM.generate_key(bit_length=256)
    repo, files = InMemoryDocumentRepository(), LocalFileStore(tmp_path, key)
    vault, queue = InMemoryVault(key, timedelta(days=1)), InMemoryJobQueue()
    doc = Document("d1", ".pdf", "h1", 5, status=Status.DONE, result={"ok": True})
    repo.add(doc)
    called = []
    worker = ProcessingWorker(repo, files, queue, vault, lambda d, c: called.append(1) or ({}, {}, None))
    worker._process("d1")
    assert called == []


def test_multi_page_digital_pdf_blanks_embedded_image_on_later_page():
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "BESCOM\nConsumer Name: Priya Sharma\nConsumer No.: 1234567890")
    p2 = doc.new_page()
    p2.insert_text((72, 72), "Annexure signature page")
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 80), False)
    pix.set_rect(pix.irect, (10, 20, 30))
    p2.insert_image(pymupdf.Rect(100, 100, 180, 180), pixmap=pix)
    _, _, redacted = pipeline.run_pipeline(Document("x", ".pdf", "", 0), doc.tobytes())
    assert redacted is not None
    with pymupdf.open(stream=redacted, filetype="pdf") as out:
        assert out[1].get_images() == []
