from fastapi import APIRouter, Request, UploadFile

from app.api.schemas import DocumentView, UploadResponse
from app.services.document_service import DocumentService

router = APIRouter()


def service(request: Request) -> DocumentService:
    return request.app.state.document_service


@router.post("/documents", status_code=202)
async def upload(file: UploadFile, request: Request) -> UploadResponse:
    svc = service(request)
    content = await file.read(svc.max_bytes + 1)  # one byte past the limit is enough to know it's too big
    doc = svc.upload(file.filename or "", content)
    return UploadResponse(document_id=doc.id, status=doc.status)


@router.get("/documents/{document_id}")
def get_document(document_id: str, request: Request) -> DocumentView:
    return DocumentView.of(service(request).get(document_id))
