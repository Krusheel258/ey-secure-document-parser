"""HTTP error handlers, request correlation logging, and security/size middleware."""

import contextvars
import logging
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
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


class BodyLimit:
    """Pure ASGI middleware: refuse a request body over ``max_bytes`` while it streams in, chunked or not."""

    def __init__(self, app, max_bytes: int) -> None:
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None and not declared.isdigit():
            return await JSONResponse({"detail": "Invalid Content-Length header"}, 400)(scope, receive, send)
        if declared is not None and int(declared) > self.max_bytes:
            return await self._too_large(scope, receive, send)
        seen = 0

        async def bounded_receive():
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > self.max_bytes:
                raise HTTPException(413, self._message())  # FastAPI passes HTTPException through form parsing
            return message

        await self.app(scope, bounded_receive, send)

    def _message(self) -> str:
        return f"File is larger than {(self.max_bytes - MULTIPART_OVERHEAD) // (1024 * 1024)} MB"

    async def _too_large(self, scope, receive, send) -> None:
        await JSONResponse({"detail": self._message()}, 413)(scope, receive, send)


def register_error_handling(app: FastAPI, max_upload_bytes: int) -> None:
    """Attach domain error mapping, sanitized 500 handling, request IDs, security headers and the body cap."""
    app.add_middleware(BodyLimit, max_bytes=max_upload_bytes + MULTIPART_OVERHEAD)

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, e: DomainError) -> JSONResponse:
        return JSONResponse({"detail": str(e)}, status_code=HTTP_STATUS.get(type(e), 400))

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, e: Exception) -> JSONResponse:
        # Log only exception class names so paths or document fragments never hit logs.
        logging.getLogger(__name__).error("unhandled api error: %s", type(e).__name__)
        return JSONResponse({"detail": "Internal server error"}, status_code=500)

    @app.middleware("http")
    async def request_context_and_headers(request: Request, call_next):
        req_id = request.headers.get("x-request-id") or uuid4().hex[:12]
        request.state.request_id = req_id
        token = request_id_ctx.set(req_id)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = req_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
            if request.url.path.startswith("/documents"):
                response.headers["Cache-Control"] = "no-store"
            return response
        finally:
            request_id_ctx.reset(token)
