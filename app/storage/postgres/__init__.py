"""PostgreSQL persistence adapters implementing ``app.storage.protocols``."""

from app.storage.postgres.pool import connect
from app.storage.postgres.queue import PostgresJobQueue
from app.storage.postgres.repository import PostgresDocumentRepository
from app.storage.postgres.vault import PostgresVault

__all__ = [
    "PostgresDocumentRepository",
    "PostgresJobQueue",
    "PostgresVault",
    "connect",
]
