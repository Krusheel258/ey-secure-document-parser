from fastapi import APIRouter, Request

router = APIRouter()


@router.get("/health")
def health() -> dict:
    return {"status": "ok"}


@router.get("/metrics")
def metrics(request: Request) -> dict:
    """Counts only (no ids, no content): documents by status / type / sensitivity, LLM calls by outcome, queue depth.
    shortcut: JSON, not the Prometheus text format; add prometheus-client once something scrapes it."""
    return request.app.state.repo.stats()
