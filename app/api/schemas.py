from datetime import datetime

from pydantic import BaseModel

from app.domain.document import Document, Status


class UploadResponse(BaseModel):
    document_id: str
    status: Status


class DocumentSummary(BaseModel):
    """Lightweight item returned by GET /documents (no full result payload)."""
    document_id: str
    file_type: str
    size_bytes: int
    status: Status
    error: str | None
    created_at: datetime

    @classmethod
    def of(cls, doc: Document) -> DocumentSummary:
        return cls(
            document_id=doc.id,
            file_type=doc.file_type,
            size_bytes=doc.size_bytes,
            status=doc.status,
            error=doc.error,
            created_at=doc.created_at,
        )


class DocumentView(BaseModel):
    """What a client sees about a document. Built from the domain object, so internal fields
    (hash, storage key) never leak by accident."""

    document_id: str
    file_type: str
    size_bytes: int
    status: Status
    result: dict | None
    error: str | None
    created_at: datetime

    @classmethod
    def of(cls, doc: Document) -> DocumentView:
        return cls(
            document_id=doc.id, file_type=doc.file_type, size_bytes=doc.size_bytes, status=doc.status,
            result=doc.result, error=doc.error, created_at=doc.created_at,
        )
