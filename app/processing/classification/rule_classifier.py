"""Phase 1 stage: deterministic, local, explainable. Each type's profile becomes a list of signals; the type's
score is their sum. Decision:
    1. eligible = reached its own min_score AND min_evidence (a title alone never makes a type)
    2. none eligible → unclassified (needs_fallback)
    3. top two eligible closer than ambiguity_margin → unclassified (needs_fallback): never guess between two
    4. else the top type."""
from dataclasses import dataclass

from app.domain.document import DocumentType
from app.processing.classification.model import (
    ClassificationResult,
    DecisionSource,
    DocumentContext,
    TypeScore,
)
from app.processing.classification.profiles import TypeProfile, profiles, settings
from app.processing.classification.signals import HeadingSignal, KeywordSignal, LayoutSignal, Signal
from app.processing.extraction.electricity_bill import extractor as electricity_bill

EVIDENCE_SIGNALS = ("strong_anchors", "supporting_terms")


@dataclass(frozen=True)
class TypeRules:
    profile: TypeProfile
    signals: tuple[Signal, ...]

    @staticmethod
    def of(profile: TypeProfile) -> TypeRules:
        s = profile.signals
        anchors = tuple(s.strong_anchors.terms)
        if profile.include_board_names:
            anchors += tuple(name for board in electricity_bill.templates() for name in board.match_any)
        groups = [KeywordSignal("strong_anchors", anchors, s.strong_anchors.weight),
                  KeywordSignal("supporting_terms", tuple(s.supporting_terms.terms), s.supporting_terms.weight)]
        if s.negative_terms:
            groups.append(KeywordSignal("negative_terms", tuple(s.negative_terms.terms), s.negative_terms.weight))
        layout = profile.layout
        return TypeRules(profile, (*groups, HeadingSignal(anchors, profile.heading.bonus), LayoutSignal(
            layout.orientation, layout.orientation_penalty, layout.min_avg_words_per_page,
            layout.max_avg_words_per_page, layout.density_penalty)))

    def score(self, ctx: DocumentContext) -> TypeScore:
        scores = tuple(signal.score(ctx) for signal in self.signals)
        evidence = len({hit for s in scores if s.signal in EVIDENCE_SIGNALS for hit in s.hits})
        total = sum(s.points for s in scores)
        eligible = total >= self.profile.min_score and evidence >= self.profile.min_evidence
        return TypeScore(self.profile.id, scores, evidence, eligible)


class RuleClassifier:
    name = "rules"
    runs_locally = True

    def __init__(self, types: list[TypeRules], ambiguity_margin: float) -> None:
        self._types, self._margin = types, ambiguity_margin

    @staticmethod
    def from_rule_files() -> RuleClassifier:
        return RuleClassifier([TypeRules.of(p) for p in profiles()], settings().ambiguity_margin)

    def classify(self, ctx: DocumentContext) -> ClassificationResult:
        if not ctx.text.strip():  # nothing any later stage could read either
            return self._result(DocumentType.UNKNOWN, "no text found, even with OCR", False, ())
        scores = tuple(sorted((t.score(ctx) for t in self._types), key=lambda s: -s.total))
        ranked = [s for s in scores if s.eligible]
        if not ranked:
            return self._result(DocumentType.UNKNOWN, "no type reached its threshold", True, scores)
        top = ranked[0]
        if len(ranked) > 1 and top.total - ranked[1].total < self._margin:
            return self._result(DocumentType.UNKNOWN, f"ambiguous: {top.document_type} {top.total} vs "
                                f"{ranked[1].document_type} {ranked[1].total}", True, scores)
        heading = next((s for s in top.signals if s.signal == "heading" and s.hits), None)
        why = f"score {top.total}, {top.evidence} of its terms" + (f", heading {heading.hits[0]!r}" if heading else "")
        return self._result(top.document_type, why, False, scores)

    def _result(self, label: DocumentType, reason: str, needs_fallback: bool,
                scores: tuple[TypeScore, ...]) -> ClassificationResult:
        return ClassificationResult(label, reason, DecisionSource.RULES, needs_fallback, scores)
