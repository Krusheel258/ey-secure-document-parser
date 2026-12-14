from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.domain.errors import (
    DocumentNotFound,
    DomainError,
    EmptyFile,
    FileTooLarge,
    UnsupportedFileType,
    VaultEntryGone,
)

HTTP_STATUS = {UnsupportedFileType: 415, FileTooLarge: 413, EmptyFile: 400, DocumentNotFound: 404, VaultEntryGone: 410}

MULTIPART_OVERHEAD = 1024 * 1024  # room for the form's own headers around the file


def register_error_handling(app: FastAPI, max_upload_bytes: int) -> None:
    """One place that turns our domain errors and oversized requests into HTTP responses."""

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, e: DomainError) -> JSONResponse:
        return JSONResponse({"detail": str(e)}, status_code=HTTP_STATUS.get(type(e), 400))

    @app.middleware("http")
    async def reject_oversized_body(request: Request, call_next):
        # Runs before FastAPI reads the body, so a huge upload is refused before it lands on disk.
        # shortcut: clients that stream without a Content-Length header still get the later size check only
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > max_upload_bytes + MULTIPART_OVERHEAD:
            limit_mb = max_upload_bytes // (1024 * 1024)
            return JSONResponse({"detail": f"File is larger than {limit_mb} MB"}, status_code=413)
        return await call_next(request)
