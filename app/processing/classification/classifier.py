"""Which kind of document is this? Decides which fields to extract, never how sensitive the document is (that
comes from the data: privacy/sensitivity.py). The entry point is ClassificationPipeline: an ordered list of local
stages; the first confident answer wins. Today one stage (rules); see ARCHITECTURE.md for Phase 2."""
import json
import logging
import time
from functools import cache

from app.domain.document import DocumentType
from app.processing.classification.model import (
    ClassificationResult,
    Classifier,
    DecisionSource,
    DocumentContext,
)
from app.processing.classification.rule_classifier import RuleClassifier

log = logging.getLogger(__name__)


class ClassificationPipeline:
    def __init__(self, stages: list[Classifier]) -> None:
        if not stages:
            raise ValueError("a classification pipeline needs at least one stage")
        if remote := [s.name for s in stages if not s.runs_locally]:
            # the type is decided before the sensitivity: an external call here could send raw PII out
            raise ValueError(f"classification stages must run locally: {remote}")
        self.stages = stages

    def classify(self, ctx: DocumentContext) -> ClassificationResult:
        start = time.perf_counter()
        result = self.stages[0].classify(ctx)
        for stage in self.stages[1:]:
            if not result.needs_fallback:
                break
            # TODO (Phase 2): a local offline model stage (ARCHITECTURE.md) answers here, only for documents the
            # rules left unclassified; its answer counts only above its own confidence floor
            result = stage.classify(ctx)
        if result.needs_fallback:  # no stage could decide: fail closed (UNKNOWN → RESTRICTED → no LLM)
            result = ClassificationResult(DocumentType.UNKNOWN, result.reason, result.decision_source, True,
                                          result.scores)
        self._log(result, ctx, time.perf_counter() - start)
        return result

    @staticmethod
    def _log(result: ClassificationResult, ctx: DocumentContext, seconds: float) -> None:
        """One structured line per document, for measuring Phase 1 accuracy: labels, scores, rule hit counts,
        latency. Never text: the hits are rule words, but even those stay out of the log."""
        log.info("classification %s", json.dumps({
            "label": result.label, "decision_source": result.decision_source,
            "needs_fallback": result.needs_fallback, "read_method": ctx.read_method, "pages": ctx.pages,
            "latency_ms": round(seconds * 1000, 1),
            "scores": {s.document_type: {"total": s.total, "evidence": s.evidence} for s in result.scores}}))


@cache
def default_pipeline() -> ClassificationPipeline:
    """Built once from the rule files (and checked at startup by app.main)."""
    return ClassificationPipeline([RuleClassifier.from_rule_files()])


def classify_text(text: str) -> ClassificationResult:
    """Text-only shortcut (tests, eval): no layout, so layout signals score 0."""
    return default_pipeline().classify(DocumentContext(text, pages=1, read_method="pdf_text_layer"))


__all__ = ["ClassificationPipeline", "ClassificationResult", "DecisionSource", "DocumentContext",
           "classify_text", "default_pipeline"]
