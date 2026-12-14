"""Canonical typed contracts for pipeline stages and the §4.6 API result."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.document import DocumentType, SensitivityLevel

ConfidenceSource = Literal["deterministic", "ocr_rule", "llm", "local_model"]


class FieldConfidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confidence: float = Field(ge=0.0, le=1.0)
    source: ConfidenceSource


class ProcessingResult(BaseModel):
    """Uniform output contract shared across all document types (PDF, image, DOCX, CSV/XLSX/JSON, UNKNOWN)."""
    model_config = ConfigDict(extra="forbid")

    document_type: DocumentType
    sensitivity_level: SensitivityLevel
    extracted_fields: dict | None = None
    field_confidence: dict[str, FieldConfidence] = Field(default_factory=dict)
    validation_errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    redaction_counts: dict[str, int] = Field(default_factory=dict)
    redacted_text: list[str] | None = None
    processing_trace: list[dict] = Field(default_factory=list)
