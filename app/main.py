from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import documents, health
from app.config import Settings
from app.pipeline import run_pipeline
from app.store.documents import InMemoryDocumentRepo
from app.worker import Worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.worker.start()  # worker runs for the app's whole life
    yield
    app.state.worker.stop()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build a fresh app with its own stores; tests call this to get a clean, isolated app."""
    app = FastAPI(title="EY Secure Document Parser", lifespan=lifespan)
    app.state.settings = settings or Settings()
    app.state.documents = InMemoryDocumentRepo()  # swapped for the Postgres repo at I8 (D13)
    app.state.worker = Worker(app.state.documents, run_pipeline)
    app.include_router(health.router)
    app.include_router(documents.router)
    return app


app = create_app()
