from fastapi import FastAPI

from app.api import documents, health
from app.config import Settings
from app.store.documents import InMemoryDocumentRepo


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build a fresh app with its own stores; tests call this to get a clean, isolated app."""
    app = FastAPI(title="EY Secure Document Parser")
    app.state.settings = settings or Settings()
    app.state.documents = InMemoryDocumentRepo()  # swapped for the Postgres repo at M4b (D13)
    app.include_router(health.router)
    app.include_router(documents.router)
    return app


app = create_app()
