import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile

from app.api.auth import REHYDRATOR, caller
from app.api.schemas import DocumentView, UploadResponse
from app.services.document_service import DocumentService

router = APIRouter(dependencies=[Depends(caller)])  # every route here needs a known key
audit = logging.getLogger("audit")


def service(request: Request) -> DocumentService:
    return request.app.state.document_service


@router.post("/documents", status_code=202)
def upload(file: UploadFile, request: Request) -> UploadResponse:
    """Plain def, not async: hashing, encrypting and the DB insert block, so FastAPI runs it in its thread pool
    instead of stalling every other request on the event loop."""
    svc = service(request)
    content = file.file.read(svc.max_bytes + 1)  # one byte past the limit is enough to know it's too big
    doc = svc.upload(file.filename or "", content)
    return UploadResponse(document_id=doc.id, status=doc.status)


@router.get("/documents/{document_id}")
def get_document(document_id: str, request: Request, rehydrate: bool = False) -> DocumentView:
    if not rehydrate:
        return DocumentView.of(service(request).get(document_id))
    if request.state.role != REHYDRATOR:
        raise HTTPException(403, "This key may not see original values")
    doc = service(request).rehydrated(document_id)  # first: a 404 must not be audited as "seen"
    actor = f"{request.state.role}:{request.state.key_id}"  # which key saw raw PII, never the values
    audit.info("document %s rehydrated by %s", document_id, actor)
    request.app.state.repo.audit("rehydrate", document_id, actor)
    return DocumentView.of(doc)


@router.get("/documents/{document_id}/redacted")
def get_redacted_file(document_id: str, request: Request) -> Response:
    """The redacted PDF: safe to share, nothing to rehydrate. 404 until processed, or if none was made."""
    content = service(request).redacted_file(document_id)
    return Response(content, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{document_id}-redacted.pdf"'})

