from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class Status(StrEnum):
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    DONE = "DONE"
    FAILED = "FAILED"


class DocumentType(StrEnum):
    """Decides which fields are extracted (classification), never how sensitive the document is."""
    EB_BILL = "EB_BILL"
    SALE_DEED = "SALE_DEED"
    PUBLIC_NOTICE = "PUBLIC_NOTICE"
    STRUCTURED_DATA = "STRUCTURED_DATA"  # CSV / Excel / JSON
    UNKNOWN = "UNKNOWN"


class SensitivityLevel(StrEnum):
    """Least to most sensitive: the order matters, the strictest level that applies wins."""
    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"
    CONFIDENTIAL = "CONFIDENTIAL"
    RESTRICTED = "RESTRICTED"

    @property
    def rank(self) -> int:
        return list(SensitivityLevel).index(self)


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
