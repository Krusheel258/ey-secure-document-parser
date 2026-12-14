"""The classification contract: what every classifier gets (DocumentContext) and gives back
(ClassificationResult). Rules today, a local model later: both speak only these types."""
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from app.domain.document import DocumentType

HEADING_LINES = 5  # the title block: the first non-empty lines (stamp-paper lines can come before "SALE DEED")


@dataclass(frozen=True)
class Layout:
    """Page shape from PyMuPDF. Unknown (None) when only text is at hand: layout signals then score 0."""
    orientation: str  # "portrait" | "landscape" (of the majority of pages)
    words_per_page: float

    @staticmethod
    def of(pages: list) -> Layout:
        """From reader.PageWords: page rects + word lists."""
        landscape = sum(p.rect.width > p.rect.height for p in pages)
        return Layout("landscape" if landscape > len(pages) / 2 else "portrait",
                      sum(len(p.words) for p in pages) / max(len(pages), 1))


@dataclass(frozen=True)
class DocumentContext:
    text: str
    pages: int
    read_method: str  # pdf_text_layer | ocr | mixed
    layout: Layout | None = None

    @property
    def heading(self) -> list[str]:
        return [line for line in self.text.splitlines() if line.strip()][:HEADING_LINES]


@dataclass(frozen=True)
class SignalScore:
    signal: str  # "strong_anchors", "heading", "layout"…
    points: float
    hits: tuple[str, ...] = ()  # which terms matched: rule words, never document text


@dataclass(frozen=True)
class TypeScore:
    document_type: DocumentType
    signals: tuple[SignalScore, ...]
    evidence: int  # distinct anchor + supporting terms found: content must confirm, whatever the title says
    eligible: bool  # reached its own min_score and min_evidence

    @property
    def total(self) -> float:
        return round(sum(s.points for s in self.signals), 2)


class DecisionSource(StrEnum):
    RULES = "rules"
    LOCAL_MODEL = "local_model"  # Phase 2 (see ARCHITECTURE.md)


@dataclass(frozen=True)
class ClassificationResult:
    label: DocumentType  # UNKNOWN when no stage could decide
    reason: str
    decision_source: DecisionSource
    needs_fallback: bool  # below threshold or ambiguous: a later stage may try; none left → UNKNOWN
    scores: tuple[TypeScore, ...] = field(default=())

    def summary(self) -> dict:
        """For the processing trace and metrics: scores and rule hit counts, never document text."""
        return {"document_type": self.label, "rule": self.reason, "decision_source": self.decision_source,
                "needs_fallback": self.needs_fallback,
                "scores": {s.document_type: {"total": s.total, "evidence": s.evidence, "eligible": s.eligible}
                           for s in self.scores}}


class Classifier(Protocol):
    """One stage of the classification pipeline. `runs_locally` must be True: a document's type is decided
    before its sensitivity is known, so nothing may leave the machine at this point."""
    name: str
    runs_locally: bool

    def classify(self, ctx: DocumentContext) -> ClassificationResult: ...
