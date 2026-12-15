import time

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.domain.document import Status
from app.main import create_app
from synthetic.eb_bills import bescom_pdf, photo_png

BILL = bescom_pdf()


KEYS = {"k-rehydrate": "rehydrator", "k-view": "viewer"}


def make_client(tmp_path, **kwargs):
    settings = Settings(max_upload_mb=1, storage_dir=tmp_path, api_keys=KEYS)
    # use with "with": it runs startup, which starts the worker
    return TestClient(create_app(settings, **kwargs), headers={"X-API-Key": "k-view"})


@pytest.fixture
def client(tmp_path):
    with make_client(tmp_path) as c:
        yield c


def upload(client, name="Ramesh_Aadhaar.pdf", content=BILL):
    return client.post("/documents", files={"file": (name, content)})


def wait_until_finished(client, doc_id, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        doc = client.get(f"/documents/{doc_id}").json()
        if doc["status"] in ("DONE", "FAILED"):
            return doc
        time.sleep(0.05)
    raise AssertionError(f"still {doc['status']} after {timeout}s")


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_upload_is_processed_in_background(client):
    res = upload(client)
    assert res.status_code == 202
    doc = wait_until_finished(client, res.json()["document_id"])
    assert doc["status"] == "DONE"
    assert doc["result"]["document_type"] == "EB_BILL"
    assert "Ramesh" not in str(doc)  # filename is never echoed back


def originals_on_disk(tmp_path):
    return [p for p in tmp_path.iterdir() if not p.name.endswith("-redacted")]


def test_file_is_stored_on_disk_under_its_id_encrypted(client, tmp_path):
    doc_id = upload(client).json()["document_id"]
    [stored] = originals_on_disk(tmp_path)
    assert stored.name == doc_id  # stored by id, never by the original name
    assert b"%PDF" not in stored.read_bytes() and b"Priya" not in stored.read_bytes()  # encrypted at rest


def test_redacted_pdf_can_be_downloaded_once_done(client):
    doc_id = upload(client).json()["document_id"]
    wait_until_finished(client, doc_id)
    res = client.get(f"/documents/{doc_id}/redacted")
    assert res.status_code == 200 and res.content.startswith(b"%PDF")
    assert client.get("/documents/nope/redacted").status_code == 404


def test_same_file_twice_gives_same_id_and_one_stored_file(client, tmp_path):
    assert upload(client).json()["document_id"] == upload(client, name="copy.pdf").json()["document_id"]
    assert len(originals_on_disk(tmp_path)) == 1


def test_different_files_give_different_ids(client):
    assert (
        upload(client, content=b"%PDF-1.4\na").json()["document_id"]
        != upload(client, content=b"%PDF-1.4\nb").json()["document_id"]
    )


@pytest.mark.parametrize("name", ["virus.exe", "notes.txt", "noextension"])
def test_rejects_unsupported_type(client, name):
    assert upload(client, name=name).status_code == 415


def test_rejects_too_large(client):
    assert upload(client, content=b"x" * (1024 * 1024 + 1)).status_code == 413


def test_rejects_empty(client):
    assert upload(client, content=b"").status_code == 400


def test_unknown_id_is_404(client):
    assert client.get("/documents/nope").status_code == 404


def test_pipeline_crash_marks_document_failed(tmp_path):
    def broken_pipeline(doc, content):
        raise ValueError("Ramesh Kumar, Aadhaar 1234")  # text that must not leak into the error

    with make_client(tmp_path, pipeline=broken_pipeline) as client:
        doc = wait_until_finished(client, upload(client).json()["document_id"])
    assert doc["status"] == "FAILED"
    assert doc["error"] == "ValueError"


def test_huge_upload_is_refused_before_it_is_read(client, tmp_path):
    res = upload(client, content=b"x" * (3 * 1024 * 1024))  # well past 1 MB limit + form overhead
    assert res.status_code == 413
    assert list(tmp_path.iterdir()) == []


def test_reuploading_a_failed_document_retries_it(tmp_path):
    calls = []

    def fails_first_time(doc, content):
        calls.append(1)
        if len(calls) == 1:
            raise TimeoutError()  # e.g. the LLM was down
        return {"document_type": "UNKNOWN", "sensitivity_level": "RESTRICTED"}, {}, None

    with make_client(tmp_path, pipeline=fails_first_time) as client:
        doc_id = upload(client).json()["document_id"]
        assert wait_until_finished(client, doc_id)["status"] == "FAILED"
        assert upload(client).json()["document_id"] == doc_id  # same document, not a new one
        doc = wait_until_finished(client, doc_id)
    assert doc["status"] == "DONE"
    assert doc["error"] is None


def test_csv_upload_comes_back_masked(client):
    from app.processing.privacy.pii import analyzer
    analyzer()  # load spaCy once up front, so the worker's first document isn't slower than the wait below
    csv = b"customer_name,mobile,aadhaar_no,notes\nPriya Sharma,9876543210,9999 4105 7058,call Ramesh on 9123456780\n"
    doc = wait_until_finished(client, upload(client, name="customers.csv", content=csv).json()["document_id"])
    assert doc["status"] == "DONE" and doc["result"]["document_type"] == "STRUCTURED_DATA"
    for raw in ("Priya", "9876543210", "9999 4105 7058", "Ramesh", "9123456780"):
        assert raw not in str(doc)  # no raw PII anywhere in the response
    assert doc["result"]["redaction_counts"] == {"PERSON": 2, "PHONE_NUMBER": 2, "IN_AADHAAR": 1}


def test_rehydrate_needs_the_rehydrator_role_and_returns_originals(client):
    from app.processing.privacy.pii import analyzer
    analyzer()
    csv = b"customer_name,mobile,aadhaar_no\nPriya Sharma,9876543210,9999 4105 7058\n"
    doc_id = upload(client, name="kyc.csv", content=csv).json()["document_id"]
    redacted = wait_until_finished(client, doc_id)["result"]["extracted_fields"]["tables"][0]["records"][0]
    assert redacted == {"customer_name": "<PERSON_1>", "mobile": "<PHONE_NUMBER_1>", "aadhaar_no": "XXXX XXXX XXXX"}

    url = f"/documents/{doc_id}?rehydrate=true"
    assert client.get(url, headers={"X-API-Key": ""}).status_code == 401
    assert client.get(url, headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get(url, headers={"X-API-Key": "k-view"}).status_code == 403
    res = client.get(url, headers={"X-API-Key": "k-rehydrate"})
    assert res.status_code == 200
    assert res.json()["result"]["extracted_fields"]["tables"][0]["records"][0] == {
        "customer_name": "Priya Sharma", "mobile": "9876543210", "aadhaar_no": "XXXX XXXX XXXX"}  # Aadhaar stays masked
    assert "Priya" not in str(client.get(f"/documents/{doc_id}").json())  # the stored result is still redacted


def test_full_text_only_when_asked(client):
    doc_id = upload(client).json()["document_id"]
    assert wait_until_finished(client, doc_id, timeout=30)["result"]["redacted_text"] is None
    text = client.get(f"/documents/{doc_id}?include=text").json()["result"]["redacted_text"]
    assert "BESCOM" in text[0] and "<PERSON_1>" in text[0]
    assert client.get(f"/documents/{doc_id}?include=everything").status_code == 422


def test_rehydrate_after_shredding_is_410(client):
    doc_id = upload(client, name="a.csv", content=b"amount\n100\n").json()["document_id"]
    wait_until_finished(client, doc_id)
    client.app.state.worker._vault.delete(doc_id)
    res = client.get(f"/documents/{doc_id}?rehydrate=true", headers={"X-API-Key": "k-rehydrate"})
    assert res.status_code == 410


def test_image_upload_is_ocrd(client):
    doc = wait_until_finished(client, upload(client, name="bill.png", content=photo_png(BILL)).json()["document_id"])
    assert doc["status"] == "DONE" and doc["result"]["document_type"] == "EB_BILL"
    assert doc["result"]["processing_trace"][0]["method"] == "ocr"


def test_metrics_count_and_retention_deletes_everything(client):
    from datetime import UTC, datetime, timedelta
    doc_id = upload(client).json()["document_id"]
    wait_until_finished(client, doc_id)
    stats = client.get("/metrics").json()
    assert stats["documents_by_status"] == {"DONE": 1} and stats["documents_by_type"] == {"EB_BILL": 1}
    svc = client.app.state.document_service
    assert svc.delete_expired(timedelta(days=30)) == 0  # young documents stay
    assert svc.delete_expired(timedelta(days=30), now=datetime.now(UTC) + timedelta(days=31)) == 1
    assert client.get(f"/documents/{doc_id}").status_code == 404
    assert client.get(f"/documents/{doc_id}/redacted").status_code == 404
    assert client.app.state.repo.audit_events[-1] == ("retention_delete", doc_id, "system")


def test_ready_is_503_when_the_worker_is_dead(tmp_path):
    with make_client(tmp_path) as client:
        client.app.state.worker.stop()
        res = client.get("/ready")
    assert res.status_code == 503 and res.json()["worker"] is False


def test_bad_config_fails_at_startup_not_on_the_first_document(tmp_path):
    with pytest.raises(ValueError):
        create_app(Settings(storage_dir=tmp_path, llm_provider="gemini", llm_model="", _env_file=None))
    with pytest.raises(ValueError):
        create_app(Settings(storage_dir=tmp_path, database_url="postgresql://x/y", vault_master_key="",
                            _env_file=None))


def test_a_decompression_bomb_image_is_refused_before_decoding():
    import pymupdf

    from app.processing.reading import reader
    pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 8000, 8000), False)  # 64 MP, tiny as a PNG
    with pytest.raises(reader.TooLarge):
        reader.to_pdf(pix.tobytes("png"), ".png")


def test_every_documents_route_needs_a_key_but_probes_dont(tmp_path):
    with make_client(tmp_path) as client:
        doc_id = upload(client).json()["document_id"]
        anonymous = {"X-API-Key": ""}
        for path in ("/documents/" + doc_id, f"/documents/{doc_id}/redacted", "/metrics"):
            assert client.get(path, headers=anonymous).status_code == 401, path
        assert client.post("/documents", files={"file": ("b.pdf", BILL)}, headers=anonymous).status_code == 401
        assert client.get("/health", headers=anonymous).status_code == 200
        assert client.get("/ready", headers=anonymous).status_code == 200


def test_ui_page_and_swagger_with_api_key_auth(client):
    assert "Secure Document Parser" in client.get("/").text
    spec = client.get("/openapi.json").json()
    assert "X-API-Key" in str(spec["components"]["securitySchemes"])


def test_delete_removes_everything_and_needs_the_rehydrator_key(client, tmp_path):
    doc_id = upload(client).json()["document_id"]
    wait_until_finished(client, doc_id)
    admin = {"X-API-Key": "k-rehydrate"}
    assert client.delete(f"/documents/{doc_id}").status_code == 403  # a viewer may not delete
    repo = client.app.state.repo
    doc = repo.get(doc_id)
    doc.status = Status.PROCESSING
    repo.update(doc)
    assert client.delete(f"/documents/{doc_id}", headers=admin).status_code == 409  # a worker is still writing
    doc.status = Status.DONE
    repo.update(doc)

    assert client.delete(f"/documents/{doc_id}", headers=admin).status_code == 204
    assert client.get(f"/documents/{doc_id}").status_code == 404 and not list(tmp_path.glob(f"{doc_id}*"))
    assert client.app.state.document_service._vault.get(doc_id) is None
    assert repo.audit_events[-1][:2] == ("delete", doc_id)
    assert client.delete(f"/documents/{doc_id}", headers=admin).status_code == 404
    assert upload(client).json()["document_id"] != doc_id  # the same file can be uploaded again
