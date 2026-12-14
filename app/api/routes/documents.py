import logging
import secrets

from fastapi import APIRouter, Header, HTTPException, Request, Response, UploadFile

from app.api.schemas import DocumentView, UploadResponse
from app.services.document_service import DocumentService

router = APIRouter()
audit = logging.getLogger("audit")

REHYDRATOR = "rehydrator"


def service(request: Request) -> DocumentService:
    return request.app.state.document_service


@router.post("/documents", status_code=202)
async def upload(file: UploadFile, request: Request) -> UploadResponse:
    svc = service(request)
    content = await file.read(svc.max_bytes + 1)  # one byte past the limit is enough to know it's too big
    doc = svc.upload(file.filename or "", content)
    return UploadResponse(document_id=doc.id, status=doc.status)


@router.get("/documents/{document_id}")
def get_document(document_id: str, request: Request, rehydrate: bool = False,
                 x_api_key: str | None = Header(default=None)) -> DocumentView:
    if not rehydrate:
        # shortcut: reading the redacted result needs no key yet; require any valid key once clients get keys
        return DocumentView.of(service(request).get(document_id))
    role = role_of(request, x_api_key)
    if role != REHYDRATOR:
        raise HTTPException(403, "This key may not see original values")
    doc = service(request).rehydrated(document_id)  # first: a 404 must not be audited as "seen"
    audit.info("document %s rehydrated by role %s", document_id, role)  # who saw raw PII, never the values
    request.app.state.repo.audit("rehydrate", document_id, role)
    return DocumentView.of(doc)


@router.get("/documents/{document_id}/redacted")
def get_redacted_file(document_id: str, request: Request) -> Response:
    """The redacted PDF: safe to share, nothing to rehydrate. 404 until processed, or if none was made."""
    content = service(request).redacted_file(document_id)
    return Response(content, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{document_id}-redacted.pdf"'})


def role_of(request: Request, api_key: str | None) -> str:
    # compare_digest: the time taken doesn't reveal how much of a guessed key was right
    for key, role in request.app.state.api_keys.items():
        if api_key and secrets.compare_digest(api_key.encode(), key.encode()):
            return role
    raise HTTPException(401, "Missing or unknown X-API-Key")
