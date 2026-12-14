"""Shared types and contracts for document classification stages."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from app.domain.document import DocumentType

HEADING_LINES = 5  # Inspect the top few non-empty lines to allow stamp-paper headers before titles.


@dataclass(frozen=True)
class Layout:
    """Document page geometry summary used as weak classification priors."""

    orientation: str  # "portrait" | "landscape" (of the majority of pages)
    words_per_page: float

    @staticmethod
    def of(pages: list) -> Layout:
        """Compute orientation and word density from extracted page word boxes."""
        landscape = sum(p.rect.width > p.rect.height for p in pages)
        return Layout("landscape" if landscape > len(pages) / 2 else "portrait",
                      sum(len(p.words) for p in pages) / max(len(pages), 1))


@dataclass(frozen=True)
class DocumentContext:
    """Input snapshot passed to each classifier stage."""

    text: str
    pages: int
    read_method: str  # pdf_text_layer | ocr | mixed
    layout: Layout | None = None

    @property
    def heading(self) -> list[str]:
        """Return the leading non-empty lines inspected for document headings."""
        return [line for line in self.text.splitlines() if line.strip()][:HEADING_LINES]


@dataclass(frozen=True)
class SignalScore:
    """Contribution and rule-term matches from a single scoring signal."""

    signal: str  # "strong_anchors", "heading", "layout"…
    points: float
    hits: tuple[str, ...] = ()  # which terms matched: rule words, never document text


@dataclass(frozen=True)
class TypeScore:
    """Aggregated signal score and threshold eligibility for one document type."""

    document_type: DocumentType
    signals: tuple[SignalScore, ...]
    evidence: int  # distinct anchor + supporting terms found: content must confirm, whatever the title says
    eligible: bool  # reached its own min_score and min_evidence

    @property
    def total(self) -> float:
        """Sum of signal points rounded for deterministic comparison."""
        return round(sum(s.points for s in self.signals), 2)


class DecisionSource(StrEnum):
    """Origin of a classification decision."""

    RULES = "rules"
    LOCAL_MODEL = "local_model"  # Phase 2 (see DESIGN.md)


@dataclass(frozen=True)
class ClassificationResult:
    """Output emitted by a classification stage or pipeline."""

    label: DocumentType  # UNKNOWN when no stage could decide
    reason: str
    decision_source: DecisionSource
    needs_fallback: bool  # below threshold or ambiguous: a later stage may try; none left → UNKNOWN
    scores: tuple[TypeScore, ...] = field(default=())

    def summary(self) -> dict:
        """Build a trace-safe summary containing scores without document text."""
        return {"document_type": self.label, "rule": self.reason, "decision_source": self.decision_source,
                "needs_fallback": self.needs_fallback,
                "scores": {s.document_type: {"total": s.total, "evidence": s.evidence, "eligible": s.eligible}
                           for s in self.scores}}


class Classifier(Protocol):
    """Protocol implemented by every local classification stage."""

    name: str
    runs_locally: bool

    def classify(self, ctx: DocumentContext) -> ClassificationResult:
        """Classify ``ctx`` without calling external network services."""
        ...
