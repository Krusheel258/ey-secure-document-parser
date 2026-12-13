import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client():
    return TestClient(create_app(Settings(max_upload_mb=1)))


def upload(client, name="bill.pdf", content=b"%PDF-1.7 hello"):
    return client.post("/documents", files={"file": (name, content)})


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_upload_then_get(client):
    res = upload(client)
    assert res.status_code == 202
    doc_id = res.json()["document_id"]

    doc = client.get(f"/documents/{doc_id}").json()
    assert doc["status"] == "QUEUED"
    assert doc["file_type"] == ".pdf"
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
