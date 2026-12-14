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
    """Readiness: the database answers and the worker thread is running. A dead worker means uploads would
    queue forever, so this goes 503 and the container's healthcheck reports it."""
    checks = {"worker": request.app.state.worker.alive}
    try:
        request.app.state.repo.get("-")  # cheapest real query: a lookup that finds nothing
        checks["database"] = True
    except Exception:  # noqa: BLE001 any driver error = not ready; the type doesn't matter here
        checks["database"] = False
    return JSONResponse({"ready": all(checks.values()), **checks}, status_code=200 if all(checks.values()) else 503)


@router.get("/metrics", dependencies=[Depends(caller)])
def metrics(request: Request) -> dict:
    """Counts only (no ids, no content): documents by status / type / sensitivity, LLM calls by outcome, queue depth.
    shortcut: JSON, not the Prometheus text format; add prometheus-client once something scrapes it."""
    return request.app.state.repo.stats()
