"""Liveness, readiness, and aggregated operational metrics endpoints."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.api.auth import caller

router = APIRouter(tags=["operations"])


@router.get("/health")
def health() -> dict:
    """Report basic process liveness for container health probes."""
    return {"status": "ok"}


@router.get("/ready")
def ready(request: Request) -> JSONResponse:
    """Verify NLP models, active worker threads, and database connectivity."""
    checks: dict[str, bool] = {"models": bool(getattr(request.app.state, "models_ready", False))}
    if request.app.state.settings.run_worker:
        checks["worker"] = request.app.state.worker.alive
    try:
        request.app.state.repo.get("readiness-probe")  # one key lookup: /ready is open and polled every few seconds
        checks["database"] = True
    except Exception:  # noqa: BLE001 Any backend error means the store is not ready.
        checks["database"] = False
    ok = all(checks.values())
    return JSONResponse({"ready": ok, **checks}, status_code=200 if ok else 503)


@router.get("/metrics", dependencies=[Depends(caller)])
def metrics(request: Request) -> dict:
    """Return aggregate counts without document IDs or sensitive content."""
    return request.app.state.document_service.stats()
