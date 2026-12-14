import json
from pathlib import Path

import pytest

from app.domain.document import DocumentType
from app.processing.classification.classifier import ClassificationPipeline, classify_text, default_pipeline
from app.processing.classification.model import ClassificationResult, DecisionSource, DocumentContext, Layout
from app.processing.classification.profiles import profiles
from app.processing.classification.rule_classifier import RuleClassifier, TypeRules

DEED = "SALE DEED\nThe Vendor sells to the Purchaser for a sale consideration, registered before the Sub-Registrar."


class FakeModel:
    """A Phase 2 stand-in: a local model that answers with a fixed label."""
    name, runs_locally = "fake_model", True

    def __init__(self, label: DocumentType) -> None:
        self.label, self.calls = label, 0

    def classify(self, ctx: DocumentContext) -> ClassificationResult:
        self.calls += 1
        return ClassificationResult(self.label, "fake", DecisionSource.LOCAL_MODEL, False)


def test_every_labelled_case_is_classified_correctly():
    cases = json.loads((Path(__file__).parent.parent / "eval" / "classifier_cases.json").read_text())
    wrong = [(c["name"], classify_text(c["text"]).label) for c in cases if classify_text(c["text"]).label != c["expected"]]
    assert wrong == []


def test_a_later_stage_runs_only_when_the_rules_cannot_decide():
    model = FakeModel(DocumentType.SALE_DEED)
    pipeline = ClassificationPipeline([*default_pipeline().stages, model])
    assert pipeline.classify(DocumentContext(DEED, 1, "pdf_text_layer")).decision_source == "rules"
    assert model.calls == 0
    result = pipeline.classify(DocumentContext("Menu\nMasala Dosa 90", 1, "pdf_text_layer"))
    assert (result.label, result.decision_source, model.calls) == ("SALE_DEED", "local_model", 1)


def test_no_stage_decides_means_unknown_and_flagged():
    result = classify_text("Menu\nMasala Dosa 90\nFilter Coffee 30")
    assert (result.label, result.needs_fallback) == ("UNKNOWN", True)


def test_a_stage_that_calls_out_is_refused():
    remote = FakeModel(DocumentType.EB_BILL)
    remote.runs_locally = False
    with pytest.raises(ValueError, match="must run locally"):
        ClassificationPipeline([*default_pipeline().stages, remote])


def test_two_types_too_close_is_unclassified_not_a_guess():
    rules = RuleClassifier([TypeRules.of(p) for p in profiles()], ambiguity_margin=100)
    result = rules.classify(DocumentContext(DEED + "\nPUBLIC NOTICE: notice is hereby given, gazette", 1, "ocr"))
    assert result.label == "UNKNOWN" and result.needs_fallback and result.reason.startswith("ambiguous")


def test_negative_terms_and_layout_lower_a_score():
    deed = classify_text(DEED).scores
    gift = classify_text(DEED + " This is a gift deed.").scores
    total = lambda scores: next(s.total for s in scores if s.document_type == "SALE_DEED")
    assert total(gift) == total(deed) - 3
    landscape = default_pipeline().classify(DocumentContext(DEED, 1, "ocr", Layout("landscape", 80)))
    assert total(landscape.scores) == total(deed) - 1


def test_the_trace_summary_holds_scores_not_text():
    summary = classify_text(DEED).summary()
    assert summary["document_type"] == "SALE_DEED" and "Vendor" not in json.dumps(summary)
