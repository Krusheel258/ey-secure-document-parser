import hashlib
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, UploadFile
from pydantic import BaseModel

from app.store.documents import Document, Status

router = APIRouter()

ALLOWED_TYPES = {".pdf", ".png", ".jpg", ".jpeg", ".docx", ".csv", ".xlsx", ".json"}


class UploadResponse(BaseModel):
    document_id: str
    status: Status


class DocumentView(BaseModel):
    document_id: str
    file_type: str
    status: Status
    result: dict | None
    error: str | None
    created_at: datetime


@router.post("/documents", status_code=202)
async def upload(file: UploadFile, request: Request) -> UploadResponse:
    # shortcut: type checked by extension only; the ingest step will check the real bytes (magic numbers)
    file_type = Path(file.filename or "").suffix.lower()
    if file_type not in ALLOWED_TYPES:
        raise HTTPException(415, f"Unsupported file type '{file_type or 'none'}'. Allowed: {sorted(ALLOWED_TYPES)}")

    max_bytes = request.app.state.settings.max_upload_mb * 1024 * 1024
    content = await file.read(max_bytes + 1)  # read one byte past the limit, so we never load a huge file whole
    if len(content) > max_bytes:
        raise HTTPException(413, f"File is larger than {request.app.state.settings.max_upload_mb} MB")
    if not content:
        raise HTTPException(400, "File is empty")

    new_doc = Document(id=str(uuid4()), file_type=file_type, sha256=hashlib.sha256(content).hexdigest(), content=content)
    doc = request.app.state.documents.add(new_doc)
    if doc is new_doc:  # a repeat upload returns the existing doc, which is already queued or processed
        request.app.state.worker.submit(doc.id)
    return UploadResponse(document_id=doc.id, status=doc.status)


@router.get("/documents/{document_id}")
def get_document(document_id: str, request: Request) -> DocumentView:
    doc = request.app.state.documents.get(document_id)
    if doc is None:
        raise HTTPException(404, "Document not found")
    return DocumentView(
        document_id=doc.id, file_type=doc.file_type, status=doc.status,
        result=doc.result, error=doc.error, created_at=doc.created_at,
    )
