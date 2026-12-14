"""Core document domain entity and classification/lifecycle enums."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class Status(StrEnum):
    """Processing lifecycle state of an uploaded document."""

    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    DONE = "DONE"
    FAILED = "FAILED"


class DocumentType(StrEnum):
    """Recognized document family used to select extraction rules."""

    EB_BILL = "EB_BILL"
    SALE_DEED = "SALE_DEED"
    PUBLIC_NOTICE = "PUBLIC_NOTICE"
    STRUCTURED_DATA = "STRUCTURED_DATA"  # CSV / Excel / JSON
    UNKNOWN = "UNKNOWN"


class SensitivityLevel(StrEnum):
    """Ordered sensitivity tiers from least to most restrictive."""

    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"
    CONFIDENTIAL = "CONFIDENTIAL"
    RESTRICTED = "RESTRICTED"

    @property
    def rank(self) -> int:
        """Numeric ordering index used when taking the strictest level."""
        return list(SensitivityLevel).index(self)


@dataclass
class Document:
    """Metadata and redacted processing outcome for a single upload.

    Raw file bytes reside in ``FileStore`` rather than the entity; original
    filenames are intentionally excluded to avoid storing PII in metadata.
    """

    id: str
    file_type: str
    sha256: str
    size_bytes: int
    status: Status = Status.QUEUED
    result: dict | None = None
    error: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
