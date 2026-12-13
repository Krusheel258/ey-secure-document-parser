from fastapi import APIRouter, HTTPException, Request, UploadFile

from app.api.schemas import DocumentView, UploadResponse
from app.domain.errors import DocumentNotFound, EmptyFile, FileTooLarge, UnsupportedFileType
from app.services.document_service import DocumentService

router = APIRouter()

HTTP_STATUS = {UnsupportedFileType: 415, FileTooLarge: 413, EmptyFile: 400, DocumentNotFound: 404}


def service(request: Request) -> DocumentService:
    return request.app.state.document_service


@router.post("/documents", status_code=202)
async def upload(file: UploadFile, request: Request) -> UploadResponse:
    svc = service(request)
    content = await file.read(svc.max_bytes + 1)  # one byte past the limit is enough to know it's too big
    try:
        doc = svc.upload(file.filename or "", content)
    except (UnsupportedFileType, FileTooLarge, EmptyFile) as e:
        raise HTTPException(HTTP_STATUS[type(e)], str(e))
    return UploadResponse(document_id=doc.id, status=doc.status)


@router.get("/documents/{document_id}")
def get_document(document_id: str, request: Request) -> DocumentView:
    try:
        return DocumentView.of(service(request).get(document_id))
    except DocumentNotFound as e:
        raise HTTPException(404, str(e))
