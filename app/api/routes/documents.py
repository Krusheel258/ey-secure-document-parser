"""Document upload, lookup, retry, erasure, and redacted download endpoints."""

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, UploadFile

from app.api.auth import REHYDRATOR, caller
from app.api.schemas import DocumentSummary, DocumentView, UploadResponse
from app.domain.document import Status
from app.services.document_service import DocumentService

router = APIRouter(dependencies=[Depends(caller)], tags=["documents"])
audit = logging.getLogger("audit")


def service(request: Request) -> DocumentService:
    """Resolve the application's configured ``DocumentService`` instance."""
    return request.app.state.document_service


@router.post("/documents", status_code=202)
def upload(file: UploadFile, request: Request) -> UploadResponse:
    """Accept an upload and queue it for asynchronous processing.

    Implemented synchronously so blocking hashing, encryption, and database writes
    run in FastAPI's thread pool rather than stalling the event loop.
    """
    svc = service(request)
    # Read one byte past max_bytes so oversized uploads fail before buffering more.
    content = file.file.read(svc.max_bytes + 1)
    doc = svc.upload(file.filename or "", content)
    return UploadResponse(document_id=doc.id, status=doc.status)


@router.get("/documents")
def list_documents(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    status: Status | None = None,
) -> list[DocumentSummary]:
    """Return paginated document summaries, optionally filtered by status."""
    return [DocumentSummary.of(d) for d in service(request).list_documents(limit=limit, offset=offset, status=status)]


@router.get("/documents/{document_id}")
def get_document(
    document_id: str, request: Request, rehydrate: bool = False, include: Literal["text"] | None = None
) -> DocumentView:
    """Fetch a document's redacted result or rehydrate PII for authorized roles; ``include=text`` adds the full text."""
    svc = service(request)
    if not rehydrate:
        return view(svc.get(document_id), include)
    if request.state.role != REHYDRATOR:
        raise HTTPException(403, "This key may not see original values")
    actor = f"{request.state.role}:{request.state.key_id}"
    doc = svc.rehydrated(document_id, actor=actor)
    if doc.status == Status.DONE:
        audit.info("document %s rehydrated by %s", document_id, actor)
    return view(doc, include)


def view(doc, include: str | None) -> DocumentView:
    """Drop the full redacted text unless asked: it can be far bigger than the fields."""
    out = DocumentView.of(doc)
    if include != "text" and out.result:
        out.result = {k: v for k, v in out.result.items() if k != "redacted_text"}
    return out


@router.post("/documents/{document_id}/retry", status_code=202)
def retry_document(document_id: str, request: Request) -> UploadResponse:
    """Re-enqueue a document currently in the ``FAILED`` state."""
    actor = f"{request.state.role}:{request.state.key_id}"
    doc = service(request).retry(document_id, actor=actor)
    return UploadResponse(document_id=doc.id, status=doc.status)


@router.get("/documents/{document_id}/redacted")
def get_redacted_file(document_id: str, request: Request) -> Response:
    """Download the redacted PDF copy of a processed document."""
    content = service(request).redacted_file(document_id)
    return Response(
        content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{document_id}-redacted.pdf"'},
    )
