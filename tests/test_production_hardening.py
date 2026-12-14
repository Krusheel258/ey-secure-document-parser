"""Regression tests for production hardening: magic bytes, crypto validation, isolation, routes, and extractors."""
import base64
import json

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.domain.document import Document, Status
from app.main import create_app
from app.processing import pipeline
from app.processing.extraction import tables
from app.processing.extraction.electricity_bill import extractor as eb_extractor
from app.processing.extraction.public_notice import extractor as notice_extractor
from app.processing.extraction.sale_deed import extractor as deed_extractor
from app.processing.llm.gateway import LlmGateway, Step
from app.processing.llm.providers.mock import MockProvider
from app.processing.privacy import document_redaction, pii
from app.storage.vault import derive_subkey
from pydantic import BaseModel
from synthetic.eb_bills import bescom_pdf


KEYS = {"k-rehydrate": "rehydrator", "k-view": "viewer"}


def _client(tmp_path, pipeline_fn=None):
    settings = Settings(max_upload_mb=1, storage_dir=tmp_path, api_keys=KEYS)
    return TestClient(create_app(settings, pipeline=pipeline_fn), headers={"X-API-Key": "k-view"})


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


def test_presend_scan_runs_on_public_raw_route_too():
    class Summary(BaseModel):
        summary: str

    step = Step("s", "v1", "System.", "$document", Summary)
    provider = MockProvider('{"summary": "ok"}')
    res, trace = LlmGateway(provider).run(
        step, "d1", "PUBLIC", "clean", raw_text="Circular from Ramesh Kumar, Aadhaar 9999 4105 7058.",
    )
    assert res is None and trace["outcome"] == "blocked_presend_scan" and provider.sent == []


def test_eb_extractor_does_not_mutate_shared_pii_analyzer():
    before = {r.name for r in pii.analyzer().registry.recognizers}
    eb_extractor.extract("BESCOM\nEnergy Charges: Rs. 500.00\nNet Amount Payable: Rs. 500.00", pii.Tokens())
    after = {r.name for r in pii.analyzer().registry.recognizers}
    assert before == after
    assert not any(r in after for r in ("AMOUNT", "DATE_VALUE", "COUNT", "NAME_SHAPE"))


def test_digital_pdf_embedded_images_are_redacted(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "BESCOM\nConsumer Name: Priya Sharma\nConsumer No.: 1234567890")
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 80), False)
    pix.set_rect(pix.irect, (200, 30, 30))
    page.insert_image(pymupdf.Rect(400, 50, 480, 130), pixmap=pix)  # < 50% area (e.g., QR code / signature)
    pdf = doc.tobytes()

    _, _, redacted = pipeline.run_pipeline(Document("x", ".pdf", "", 0), pdf)
    assert redacted is not None
    with pymupdf.open(stream=redacted, filetype="pdf") as out:
        assert "Priya" not in out[0].get_text()
        assert out[0].get_images() == []  # embedded image pixels scrubbed/removed by redaction


def test_list_retry_delete_routes_and_request_id(tmp_path):
    def fail_once_then_pass():
        calls = 0

        def _pipe(doc, content):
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

        return _pipe

    with _client(tmp_path, pipeline_fn=fail_once_then_pass()) as client:
        res = client.post("/documents", files={"file": ("b.pdf", bescom_pdf())}, headers={"X-Request-ID": "req-abc"})
        assert res.status_code == 202 and res.headers["X-Request-ID"] == "req-abc"
        doc_id = res.json()["document_id"]

        # wait for failure
        import time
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

        # Cannot retry a DONE document
        assert client.post(f"/documents/{doc_id}/retry").status_code == 409
        # Viewer cannot delete documents; rehydrator/admin can
        assert client.delete(f"/documents/{doc_id}").status_code == 403
        assert client.delete(f"/documents/{doc_id}", headers={"X-API-Key": "k-rehydrate"}).status_code == 204
        assert client.get(f"/documents/{doc_id}").status_code == 404


def test_sale_deed_handles_real_world_party_variants():
    text = (
        "SALE DEED\nDocument No.: 123/2026\n"
        "VENDOR: Ramesh Kumar, son of Venkatesan, residing at 10 Anna Nagar, Chennai\n"
        "PURCHASER: Lakshmi Devi, wife of Suresh Babu, age: 42 years, residing at 22 Velachery, Chennai\n"
        "Sale Consideration: Rs. 25,00,000/- (Rupees Twenty Five Lakh only)\n"
        "Date of Registration: 15-05-2026\nSRO: Adyar\n"
        "WITNESSES:\n1) K. Murugan\n2) S. Anitha\n"
    )
    out, _ = deed_extractor.extract(text, pii.Tokens())
    fields = out["extracted_fields"]
    assert len(fields["sellers"]) == 1 and len(fields["buyers"]) == 1
    assert fields["sellers"][0]["relationship"].startswith("S/o ")
    assert fields["buyers"][0]["age"] == 42
    assert fields["registration_date"] == "15-05-2026"
    assert len(fields["witnesses"]) == 2


def test_public_notice_prefers_header_date_over_body_citation():
    text = (
        "            PUBLISHED BY AUTHORITY\n"
        "            GOVERNMENT OF INDIA\n"
        "            Ministry of Power\n"
        "            NOTIFICATION\n"
        "            F. No. 11/2026-Tariff\n"
        "            Dated: 12-08-2026\n\n"
        "In supersession of Notification No. 4/2018 dated 01-01-2018, the Ministry hereby issues revised norms."
    )
    out, _ = notice_extractor.extract(text, pii.Tokens())
    assert out["extracted_fields"]["issuing_authority"] == "GOVERNMENT OF INDIA"
    assert out["extracted_fields"]["date"] == "12-08-2026"
    assert out["extracted_fields"]["reference_number"] == "F. No. 11/2026-Tariff"

    # Street door number "No. 22, Temple Street" must not be mistaken for a notice reference_number
    street_text = "PUBLIC NOTICE\nMy client intends to buy No. 22, Temple Street, Bengaluru.\nDate: 10-11-2026"
    street_out, _ = notice_extractor.extract(street_text, pii.Tokens())
    assert street_out["extracted_fields"]["reference_number"] is None


def test_structured_table_truncation_cap():
    rows = "\n".join(f"item_{i},{i}" for i in range(15))
    csv = f"item,amount\n{rows}\n".encode()
    res, _ = tables.process(".csv", csv, max_inline_rows=10)
    t = res["extracted_fields"]["tables"][0]
    assert len(t["records"]) == 10 and t["truncated"] is True and t["total_rows"] == 15
    assert any("truncated" in w for w in res["warnings"])


def test_uniform_processing_result_keys_across_all_types():
    expected_keys = {
        "document_type", "sensitivity_level", "extracted_fields", "field_confidence",
        "validation_errors", "warnings", "redaction_counts", "redacted_text", "processing_trace",
    }
    unknown_res, _ = pipeline.process_text(["Random memo with no known structure"])
    csv_res, _ = tables.process(".csv", b"amount\n100\n")
    assert set(unknown_res.keys()) == expected_keys
    assert set(csv_res.keys()) == expected_keys


def test_architecture_import_boundaries():
    """Enforce brief §4.5 (no LLM SDK/HTTP client outside llm/) and pure stdlib domain/."""
    import ast
    import sys
    from pathlib import Path

    app_root = Path(__file__).resolve().parent.parent / "app"
    forbidden_llm = {"openai", "anthropic", "google", "litellm", "groq", "ollama", "httpx", "requests", "urllib"}
    for path in app_root.rglob("*.py"):
        rel = path.relative_to(app_root)
        tree = ast.parse(path.read_text())
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split(".")[0])
        if rel.parts[0] == "domain":
            non_stdlib = [m for m in imports if m not in sys.stdlib_module_names and m != "app"]
            assert non_stdlib == [], f"domain file {rel} imports non-stdlib: {non_stdlib}"
        if not (len(rel.parts) >= 2 and rel.parts[:2] == ("processing", "llm")):
            bad = sorted(imports & forbidden_llm)
            assert bad == [], f"LLM/HTTP module {bad} imported outside app/processing/llm in {rel}"


def test_ocr_retries_with_backoff_on_transient_failure(monkeypatch):
    from app.processing.reading import ocr
    from synthetic.eb_bills import bescom_pdf, scanned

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


def test_security_headers_present_on_document_responses(tmp_path):
    with _client(tmp_path) as client:
        res = client.get("/documents")
        assert res.headers["X-Content-Type-Options"] == "nosniff"
        assert res.headers["X-Frame-Options"] == "DENY"
        assert res.headers["Referrer-Policy"] == "no-referrer"
        assert res.headers["Cache-Control"] == "no-store"


def test_gateway_blocks_raw_pii_echoed_in_llm_reply():
    class Summary(BaseModel):
        summary: str

    step = Step("s", "v1", "System.", "$document", Summary)
    provider = MockProvider('{"summary": "Call Ramesh Kumar at 9876543210"}')
    res, trace = LlmGateway(provider).run(step, "d1", "CONFIDENTIAL", "Call <PERSON_1> at <PHONE_NUMBER_1>")
    assert res is None and trace["outcome"] == "blocked_response_scan"
