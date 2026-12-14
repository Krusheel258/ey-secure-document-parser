"""Document upload, lookup, retry, erasure, and redacted download endpoints."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, UploadFile

from app.api.auth import DELETE_ROLES, REHYDRATOR, caller
from app.api.schemas import DocumentSummary, DocumentView, UploadResponse
from app.domain.document import Status
from app.services.document_service import DocumentService

router = APIRouter(dependencies=[Depends(caller)])  # every route here needs a known key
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
    content = file.file.read(svc.max_bytes + 1)  # one byte past the limit is enough to know it's too big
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
def get_document(document_id: str, request: Request, rehydrate: bool = False) -> DocumentView:
    """Fetch a document's redacted result or rehydrate PII for authorized roles."""
    svc = service(request)
    if not rehydrate:
        return DocumentView.of(svc.get(document_id))
    if request.state.role != REHYDRATOR:
        raise HTTPException(403, "This key may not see original values")
    actor = f"{request.state.role}:{request.state.key_id}"
    doc = svc.rehydrated(document_id, actor=actor)
    if doc.status == Status.DONE:
        audit.info("document %s rehydrated by %s", document_id, actor)
    return DocumentView.of(doc)


@router.post("/documents/{document_id}/retry", status_code=202)
def retry_document(document_id: str, request: Request) -> UploadResponse:
    """Re-enqueue a document currently in the ``FAILED`` state."""
    actor = f"{request.state.role}:{request.state.key_id}"
    doc = service(request).retry(document_id, actor=actor)
    return UploadResponse(document_id=doc.id, status=doc.status)


@router.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: str, request: Request) -> Response:
    """Permanently delete a document's files, vault keys, and database record."""
    if request.state.role not in DELETE_ROLES:
        raise HTTPException(403, "This key may not delete documents")
    actor = f"{request.state.role}:{request.state.key_id}"
    service(request).delete_document(document_id, actor=actor)
    audit.info("document %s deleted by %s", document_id, actor)
    return Response(status_code=204)


@router.get("/documents/{document_id}/redacted")
def get_redacted_file(document_id: str, request: Request) -> Response:
    """Download the redacted PDF copy of a processed document."""
    content = service(request).redacted_file(document_id)
    return Response(
        content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{document_id}-redacted.pdf"'},
    )
