"""Local multi-stage document classification pipeline.

Document type determines which extractor runs; sensitivity is scored separately
from detected content. All stages must run locally because sensitivity is not
known prior to classification.
"""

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
    """Ordered sequence of local classifiers where the first confident result wins."""

    def __init__(self, stages: list[Classifier]) -> None:
        """Configure the pipeline with one or more local classifier stages."""
        if not stages:
            raise ValueError("a classification pipeline needs at least one stage")
        if remote := [s.name for s in stages if not s.runs_locally]:
            # Sensitivity is unknown before classification, so remote calls are unsafe here.
            # the type is decided before the sensitivity: an external call here could send raw PII out
            raise ValueError(f"classification stages must run locally: {remote}")
        self.stages = stages

    def classify(self, ctx: DocumentContext) -> ClassificationResult:
        """Evaluate stages in order, failing closed to ``UNKNOWN`` if unresolved."""
        start = time.perf_counter()
        result = self.stages[0].classify(ctx)
        for stage in self.stages[1:]:
            if not result.needs_fallback:
                break
            # TODO (Phase 2): a local offline model stage (DESIGN.md) answers here, only for documents the
            # rules left unclassified; its answer counts only above its own confidence floor
            result = stage.classify(ctx)
        if result.needs_fallback:  # no stage could decide: fail closed (UNKNOWN → RESTRICTED → no LLM)
            result = ClassificationResult(
                DocumentType.UNKNOWN,
                result.reason,
                result.decision_source,
                True,
                result.scores,
            )
        self._log(result, ctx, time.perf_counter() - start)
        return result

    @staticmethod
    def _log(result: ClassificationResult, ctx: DocumentContext, seconds: float) -> None:
        log.info("classification %s", json.dumps({
            "label": result.label,
            "decision_source": result.decision_source,
            "needs_fallback": result.needs_fallback,
            "read_method": ctx.read_method,
            "pages": ctx.pages,
            "latency_ms": round(seconds * 1000, 1),
            "scores": {s.document_type: {"total": s.total, "evidence": s.evidence} for s in result.scores},
        }))


@cache
def default_pipeline() -> ClassificationPipeline:
    """Build and cache the default rule-based classification pipeline."""
    return ClassificationPipeline([RuleClassifier.from_rule_files()])


def classify_text(text: str) -> ClassificationResult:
    """Classify plain text without page layout metadata (for tests and evaluation)."""
    return default_pipeline().classify(DocumentContext(text, pages=1, read_method="pdf_text_layer"))


__all__ = ["ClassificationPipeline", "ClassificationResult", "DecisionSource", "DocumentContext",
           "classify_text", "default_pipeline"]
