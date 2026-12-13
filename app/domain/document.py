from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class Status(StrEnum):
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    DONE = "DONE"
    FAILED = "FAILED"


@dataclass
class Document:
    """Metadata about one upload. The file's bytes live in the FileStore, not here."""

    id: str
    file_type: str  # ".pdf", ".csv"...; the filename itself is not kept, it can hold PII ("Ramesh_Aadhaar.pdf")
    sha256: str
    size_bytes: int
    status: Status = Status.QUEUED
    result: dict | None = None
    error: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
