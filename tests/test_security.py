"""Security controls: auth, crypto key derivation, magic bytes, LLM scans, zip bombs, and redaction."""

import base64
import io
import zipfile

import pymupdf
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.config import Settings
from app.domain.document import Document
from app.main import create_app
from app.processing import pipeline
from app.processing.extraction import tables
from app.processing.extraction.electricity_bill import extractor as eb_extractor
from app.processing.llm.gateway import LlmGateway
from app.processing.llm.providers.mock import MockProvider
from app.processing.llm.steps import Step
from app.processing.privacy import pii
from app.processing.reading import docx
from app.storage.crypto import derive_subkey

KEYS = {"k-rehydrate": "rehydrator", "k-view": "viewer", "": "admin"}


def _client(tmp_path, **setting_overrides):
    settings = Settings(max_upload_mb=1, storage_dir=tmp_path, api_keys=KEYS, _env_file=None, **setting_overrides)
    return TestClient(create_app(settings), headers={"X-API-Key": "k-view"}, raise_server_exceptions=False)


def test_spoofed_extension_is_rejected_by_magic_bytes(tmp_path):
    with _client(tmp_path) as client:
        assert client.post("/documents", files={"file": ("evil.pdf", b"<html><script>alert(1)</script></html>")}).status_code == 415
        assert client.post("/documents", files={"file": ("fake.png", b"%PDF-1.4\nnot-a-png")}).status_code == 415
        assert client.post("/documents", files={"file": ("fake.docx", b"plain text not a zip")}).status_code == 415
        assert client.post("/documents", files={"file": ("bad.json", b"not json at all")}).status_code == 415


def test_master_key_length_and_base64_validated_at_startup(tmp_path):
    bad_b64 = Settings(storage_dir=tmp_path, vault_master_key="not-base64!!!", _env_file=None)
    short_key = Settings(storage_dir=tmp_path, vault_master_key=base64.b64encode(b"too-short").decode(), _env_file=None)
    with pytest.raises(ValueError, match="base64"):
        create_app(bad_b64)
    with pytest.raises(ValueError, match="32 bytes"):
        create_app(short_key)


def test_hkdf_subkeys_are_domain_separated():
    master = b"m" * 32
    k_file = derive_subkey(master, "file-store")
    k_vault = derive_subkey(master, "vault")
    assert len(k_file) == 32 and len(k_vault) == 32 and k_file != k_vault


def test_presend_and_postresponse_llm_scans_block_raw_pii():
    class Summary(BaseModel):
        summary: str

    step = Step("s", "v1", "System.", "$document", Summary)
    provider = MockProvider('{"summary": "ok"}')
    res, trace = LlmGateway(provider).run(
        step, "d1", "PUBLIC", "clean", raw_text="Circular from Ramesh Kumar, Aadhaar 9999 4105 7058.",
    )
    assert res is None and trace["outcome"] == "blocked_presend_scan" and provider.sent == []

    echo_provider = MockProvider('{"summary": "Call Ramesh Kumar at 9876543210"}')
    res2, trace2 = LlmGateway(echo_provider).run(step, "d1", "CONFIDENTIAL", "Call <PERSON_1> at <PHONE_NUMBER_1>")
    assert res2 is None and trace2["outcome"] == "blocked_response_scan"


def test_eb_extractor_does_not_mutate_shared_pii_analyzer():
    before = {r.name for r in pii.analyzer().registry.recognizers}
    eb_extractor.extract("BESCOM\nEnergy Charges: Rs. 500.00\nNet Amount Payable: Rs. 500.00", pii.Tokens())
    after = {r.name for r in pii.analyzer().registry.recognizers}
    assert before == after
    assert not any(r in after for r in ("AMOUNT", "DATE_VALUE", "COUNT", "NAME_SHAPE"))


def test_digital_pdf_embedded_images_are_redacted_across_pages():
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "BESCOM ELECTRICITY BILL\nConsumer Name: Priya Sharma\nConsumer No.: 1234567890\n"
                             "Address: No. 4, MG Road, Bengaluru - 560001\nUnits Consumed: 120\nNet Amount Payable: Rs. 940.00")
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 80), False)
    pix.set_rect(pix.irect, (200, 30, 30))
    p1.insert_image(pymupdf.Rect(400, 50, 480, 130), pixmap=pix)
    p2 = doc.new_page()
    p2.insert_text((72, 72), "Annexure signature page")
    p2.insert_image(pymupdf.Rect(100, 100, 180, 180), pixmap=pix)
    _, _, redacted = pipeline.run_pipeline(Document("x", ".pdf", "", 0), doc.tobytes())
    assert redacted is not None
    with pymupdf.open(stream=redacted, filetype="pdf") as out:
        assert "Priya" not in out[0].get_text()
        assert out[0].get_images() == [] and out[1].get_images() == []


def test_security_headers_and_auth_hardening(tmp_path):
    with _client(tmp_path) as client:
        res = client.get("/documents")
        assert res.status_code == 200
        assert res.headers["X-Content-Type-Options"] == "nosniff"
        assert res.headers["X-Frame-Options"] == "DENY"
        assert res.headers["Referrer-Policy"] == "no-referrer"
        assert res.headers["Cache-Control"] == "no-store"
        assert client.get("/documents", headers={"X-API-Key": ""}).status_code == 401
        assert client.get("/documents/..%2Fetc%2Fpasswd").status_code == 404
        assert client.get("/documents/bad%0d%0aheader").status_code == 404
        assert client.get("/documents/invalid$id").status_code == 404
        assert client.post("/documents", content=b"x", headers={"Content-Length": "not-a-number"}).status_code == 400


def test_disable_docs_and_sanitized_500_without_pii_leak(tmp_path):
    with _client(tmp_path, disable_docs=True) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/health").status_code == 200

        def boom(*_args, **_kwargs):
            raise RuntimeError("SECRET PII Ramesh Kumar 9999 4105 7058")

        client.app.state.document_service.list_documents = boom
        res = client.get("/documents")
        assert res.status_code == 500
        assert res.json() == {"detail": "Internal server error"}
        assert "Ramesh" not in res.text and "9999" not in res.text


def test_docx_and_xlsx_zip_bomb_protections(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "word/document.xml",
            b"<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'>"
            b"<w:body><w:p><w:t>" + b"A" * 2048 + b"</w:t></w:p></w:body></w:document>",
        )
    monkeypatch.setattr(docx, "MAX_XML_BYTES", 512)
    with pytest.raises(docx.BadDocx, match="too large"):
        docx.paragraphs(buf.getvalue())

    import pandas as pd

    xbuf = io.BytesIO()
    with pd.ExcelWriter(xbuf) as w:
        pd.DataFrame({"a": ["x" * 200] * 10}).to_excel(w, index=False)
    monkeypatch.setattr(tables, "MAX_XLSX_UNCOMPRESSED_BYTES", 100)
    with pytest.raises(tables.BadStructuredFile, match="XlsxTooLarge"):
        tables.parse(".xlsx", xbuf.getvalue())
    with pytest.raises(tables.BadStructuredFile):
        tables.parse(".json", b"{bad json")
