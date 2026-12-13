import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.worker import Worker


@pytest.fixture
def client():
    with TestClient(create_app(Settings(max_upload_mb=1))) as c:  # "with" runs startup/shutdown, so the worker runs
        yield c


def upload(client, name="bill.pdf", content=b"%PDF-1.7 hello"):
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


def test_upload_then_get(client):
    res = upload(client)
    assert res.status_code == 202
    doc_id = res.json()["document_id"]

    doc = wait_until_finished(client, doc_id)
    assert doc["status"] == "DONE"
    assert doc["result"]["file_type"] == ".pdf"
    assert "bill" not in str(doc)  # filename is never echoed back


def test_same_file_twice_gives_same_id(client):
    assert upload(client).json()["document_id"] == upload(client, name="copy.pdf").json()["document_id"]


def test_different_files_give_different_ids(client):
    assert upload(client, content=b"a").json()["document_id"] != upload(client, content=b"b").json()["document_id"]


@pytest.mark.parametrize("name", ["virus.exe", "notes.txt", "noextension"])
def test_rejects_unsupported_type(client, name):
    assert upload(client, name=name).status_code == 415


def test_rejects_too_large(client):
    assert upload(client, content=b"x" * (1024 * 1024 + 1)).status_code == 413


def test_rejects_empty(client):
    assert upload(client, content=b"").status_code == 400


def test_unknown_id_is_404(client):
    assert client.get("/documents/nope").status_code == 404


def test_pipeline_crash_marks_document_failed():
    def broken_pipeline(doc):
        raise ValueError("Ramesh Kumar, Aadhaar 1234")  # text that must not leak into the error

    app = create_app()
    app.state.worker = Worker(app.state.documents, broken_pipeline)
    with TestClient(app) as client:
        doc = wait_until_finished(client, upload(client).json()["document_id"])
    assert doc["status"] == "FAILED"
    assert doc["error"] == "ValueError"
