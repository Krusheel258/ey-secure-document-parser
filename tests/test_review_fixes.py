"""Regressions found in the full code review."""

import io
import zipfile
from datetime import UTC, datetime, timedelta

import pymupdf
import pytest

from app.domain.document import Document, Status
from app.processing.extraction import tables
from app.processing.reading import docx
from app.processing.worker import ProcessingWorker
from app.services.document_service import DocumentService
from app.storage.file_store import LocalFileStore, redacted_key
from app.storage.memory import InMemoryDocumentRepository, InMemoryJobQueue, InMemoryVault

KEY = b"k" * 32


def stores(tmp_path):
    return (InMemoryDocumentRepository(), LocalFileStore(tmp_path, KEY), InMemoryJobQueue(),
            InMemoryVault(KEY, timedelta(days=1)))


def test_a_word_file_with_long_paragraphs_keeps_all_its_text():
    paragraph = "The vendor hereby agrees to sell the scheduled property to the purchaser. " * 6
    body = f"<w:p><w:r><w:t>{paragraph}</w:t></w:r></w:p>" * 40
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>')
    text = " ".join(p.get_text() for p in pymupdf.open(stream=docx.to_pdf(file.getvalue())))
    assert text.split() == (paragraph * 40).split()


def test_a_trailing_comma_on_every_csv_row_does_not_shift_the_columns():
    frame = tables.parse(".csv", b"name,city\nRamesh,Pune,\nSita,Goa,\n")["csv"]
    assert frame.to_dict("records") == [{"name": "Ramesh", "city": "Pune"}, {"name": "Sita", "city": "Goa"}]


def test_a_retry_that_cannot_be_queued_stays_retryable(tmp_path):
    repo, files, jobs, vault = stores(tmp_path)
    repo.add(Document("d1", ".pdf", "h", 5, status=Status.FAILED))
    service = DocumentService(repo, files, jobs, vault, max_bytes=1000)
    working, jobs.enqueue = jobs.enqueue, lambda _: (_ for _ in ()).throw(ConnectionError())
    with pytest.raises(ConnectionError):
        service.retry("d1")
    assert repo.get("d1").status == Status.FAILED
    jobs.enqueue = working
    assert service.retry("d1").status == Status.QUEUED


def test_a_withheld_redacted_file_replaces_an_earlier_one(tmp_path):
    repo, files, jobs, vault = stores(tmp_path)
    repo.add(Document("d1", ".pdf", "h", 5))
    files.put("d1", b"original")
    files.put(redacted_key("d1"), b"from an earlier attempt")
    ProcessingWorker(repo, files, jobs, vault, lambda doc, content: ({}, {}, None))._process("d1")
    with pytest.raises(FileNotFoundError):
        files.get(redacted_key("d1"))


def test_one_document_that_cannot_be_deleted_does_not_stop_retention(tmp_path):
    repo, files, jobs, vault = stores(tmp_path)
    old = datetime.now(UTC) - timedelta(days=9)
    for name in ("bad", "good"):
        repo.add(Document(name, ".pdf", name, 5, created_at=old))
    delete = files.delete
    files.delete = lambda key: (_ for _ in ()).throw(PermissionError()) if key == "bad" else delete(key)
    service = DocumentService(repo, files, jobs, vault, max_bytes=1000)
    assert service.delete_expired(timedelta(days=1)) == 1
    assert repo.get("good") is None and repo.get("bad") is not None
