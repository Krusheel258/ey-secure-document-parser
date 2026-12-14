from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.api.auth import caller

router = APIRouter()


@router.get("/health")
def health() -> dict:
    """Liveness: the process answers. Restart it only if this fails."""
    return {"status": "ok"}


@router.get("/ready")
def ready(request: Request) -> JSONResponse:
    """Readiness: DB answers, NLP models are warm, and in-process worker (if enabled) is running."""
    checks: dict[str, bool] = {"models": bool(getattr(request.app.state, "models_ready", False))}
    if request.app.state.settings.run_worker:
        checks["worker"] = request.app.state.worker.alive
    try:
        request.app.state.document_service.stats()
        checks["database"] = True
    except Exception:  # noqa: BLE001 any driver error = not ready; the type doesn't matter here
        checks["database"] = False
    ok = all(checks.values())
    return JSONResponse({"ready": ok, **checks}, status_code=200 if ok else 503)


@router.get("/metrics", dependencies=[Depends(caller)])
def metrics(request: Request) -> dict:
    """Counts only (no ids, no content): documents by status / type / sensitivity, redactions, LLM calls, queue."""
    return request.app.state.document_service.stats()
