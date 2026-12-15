"""Pydantic API response models separating public views from internal domain fields."""

from datetime import datetime

from pydantic import BaseModel

from app.domain.document import Document, Status
from app.processing.models import ProcessingResult


class UploadResponse(BaseModel):
    """Response returned when a document is accepted or queued for processing."""

    document_id: str
    status: Status


class DocumentSummary(BaseModel):
    """Compact document metadata returned by paginated list endpoints."""

    document_id: str
    file_type: str
    size_bytes: int
    status: Status
    error: str | None
    created_at: datetime

    @classmethod
    def of(cls, doc: Document) -> DocumentSummary:
        """Build a ``DocumentSummary`` from a domain ``Document``."""
        return cls(
            document_id=doc.id,
            file_type=doc.file_type,
            size_bytes=doc.size_bytes,
            status=doc.status,
            error=doc.error,
            created_at=doc.created_at,
        )


class DocumentView(BaseModel):
    """Full client representation of a document excluding internal hashes."""

    document_id: str
    file_type: str
    size_bytes: int
    status: Status
    result: ProcessingResult | None
    error: str | None
    created_at: datetime

    @classmethod
    def of(cls, doc: Document) -> DocumentView:
        """Build a ``DocumentView`` from a domain ``Document``."""
        return cls(
            document_id=doc.id,
            file_type=doc.file_type,
            size_bytes=doc.size_bytes,
            status=doc.status,
            result=doc.result,
            error=doc.error,
            created_at=doc.created_at,
        )
