"""Pydantic schemas and loaders for YAML classification profiles and thresholds."""

from typing import Literal, Self

from pydantic import Field, model_validator

from app.core.rules import Rules, load, load_dir
from app.domain.document import DocumentType


class TermGroup(Rules):
    """Weighted group of vocabulary terms matched by the rule classifier."""

    weight: float
    # shortcut: exact whole-word matching only; add "fuzzy" (OCR-tolerant) here once a matcher exists
    match: Literal["exact"] = "exact"
    terms: list[str] = Field(min_length=1)


class HeadingRule(Rules):
    """Score bonus awarded when an anchor appears in a document heading line."""

    bonus: float = Field(gt=0)


class LayoutRule(Rules):
    """Weak geometry priors that penalize grossly mismatched page shapes."""

    orientation: Literal["portrait", "landscape"] | None = None
    orientation_penalty: float = Field(0.0, le=0)
    min_avg_words_per_page: float | None = None
    max_avg_words_per_page: float | None = None
    density_penalty: float = Field(0.0, le=0)


class Signals(Rules):
    """Signal term groups for one document type profile."""

    strong_anchors: TermGroup  # title-like phrases: alone almost enough
    supporting_terms: TermGroup  # the type's own vocabulary
    negative_terms: TermGroup | None = None  # words that say "not this type"

    @model_validator(mode="after")
    def _signs(self) -> Self:
        if self.strong_anchors.weight <= 0 or self.supporting_terms.weight <= 0:
            raise ValueError("strong_anchors and supporting_terms need a positive weight")
        if self.negative_terms and self.negative_terms.weight >= 0:
            raise ValueError("negative_terms need a negative weight")
        return self


class TypeProfile(Rules):
    """Complete classification profile for a single ``DocumentType``."""

    id: DocumentType
    description: str
    min_score: float = Field(gt=0)
    min_evidence: int = Field(ge=1)  # distinct anchor + supporting terms: content must confirm, whatever the title
    include_board_names: bool = False  # electricity boards' names (extraction/electricity_bill/boards) are anchors
    signals: Signals
    heading: HeadingRule
    layout: LayoutRule = LayoutRule()


class ClassifierSettings(Rules):
    """Global settings shared across rule classification profiles."""

    ambiguity_margin: float = Field(gt=0)  # top two types closer than this → unclassified, needs_fallback


def settings() -> ClassifierSettings:
    """Load global classifier thresholds from ``classification/rules.yaml``."""
    return load("classification/rules.yaml", ClassifierSettings)


def profiles() -> list[TypeProfile]:
    """Load and verify one unique profile per file under ``classification/types``."""
    found = load_dir("classification/types", TypeProfile)
    ids = [p.id for p in found]
    if len(set(ids)) != len(ids):
        raise ValueError(f"classification/types: one file per document type, got {sorted(ids)}")
    return found
