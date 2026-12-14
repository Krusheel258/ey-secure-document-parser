"""HTTP error handlers, request correlation logging, and security/size middleware."""

import contextvars
import logging
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.domain.errors import (
    DocumentNotFound,
    DomainError,
    EmptyFile,
    FileTooLarge,
    InvalidStateError,
    UnsupportedFileType,
    VaultEntryGone,
)

HTTP_STATUS = {
    UnsupportedFileType: 415,
    FileTooLarge: 413,
    EmptyFile: 400,
    DocumentNotFound: 404,
    VaultEntryGone: 410,
    InvalidStateError: 409,
}

MULTIPART_OVERHEAD = 1024 * 1024  # room for the form's own headers around the file
request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


class RequestIdFilter(logging.Filter):
    """Inject the current HTTP request ID (or ``'-'`` outside requests) into log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Populate ``record.request_id`` from contextvars."""
        record.request_id = request_id_ctx.get()
        return True


class _BodyTooLarge(Exception):
    pass


def register_error_handling(app: FastAPI, max_upload_bytes: int) -> None:
    """Attach domain error mapping, sanitized 500 handling, request IDs, and body caps."""

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, e: DomainError) -> JSONResponse:
        return JSONResponse({"detail": str(e)}, status_code=HTTP_STATUS.get(type(e), 400))

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, e: Exception) -> JSONResponse:
        # Log only exception class names so paths or document fragments never hit logs.
        logging.getLogger(__name__).error("unhandled api error: %s", type(e).__name__)
        return JSONResponse({"detail": "Internal server error"}, status_code=500)

    @app.middleware("http")
    async def request_context_and_limits(request: Request, call_next):
        req_id = request.headers.get("x-request-id") or uuid4().hex[:12]
        request.state.request_id = req_id
        token = request_id_ctx.set(req_id)
        limit = max_upload_bytes + MULTIPART_OVERHEAD
        limit_mb = max_upload_bytes // (1024 * 1024)
        try:
            declared = request.headers.get("content-length")
            if declared is not None:
                if not declared.isdigit():
                    return JSONResponse({"detail": "Invalid Content-Length header"}, status_code=400)
                if int(declared) > limit:
                    return JSONResponse({"detail": f"File is larger than {limit_mb} MB"}, status_code=413)
            elif request.method in ("POST", "PUT", "PATCH"):
                # Chunked uploads omit Content-Length: cap the stream before Starlette spools it to disk.
                orig_receive = request._receive
                seen = 0

                async def bounded_receive():
                    nonlocal seen
                    message = await orig_receive()
                    if message.get("type") == "http.request":
                        seen += len(message.get("body", b""))
                        if seen > limit:
                            raise _BodyTooLarge()
                    return message

                request._receive = bounded_receive

            try:
                response = await call_next(request)
            except _BodyTooLarge:
                return JSONResponse({"detail": f"File is larger than {limit_mb} MB"}, status_code=413)
            response.headers["X-Request-ID"] = req_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
            if request.url.path.startswith("/documents"):
                response.headers["Cache-Control"] = "no-store"
            return response
        finally:
            request_id_ctx.reset(token)
