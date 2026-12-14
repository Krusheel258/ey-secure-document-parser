"""Data-driven document sensitivity classification with per-type safety floors."""

from app.core.rules import Rules, load
from app.domain.document import DocumentType, SensitivityLevel
from app.processing.text_match import words_in


class SensitivityRules(Rules):
    """PII-to-sensitivity mapping and per-type expectations loaded from YAML."""

    restricted_entities: list[str]
    internal_entities: list[str]
    not_personal: list[str]
    private_person_markers: list[str]
    expected: dict[DocumentType, list[str]]
    minimum: dict[DocumentType, SensitivityLevel]


def rules() -> SensitivityRules:
    """Load sensitivity policy rules from ``privacy/sensitivity.yaml``."""
    return load("privacy/sensitivity.yaml", SensitivityRules)


def markers_in(text: str) -> list[str]:
    """Return private-person relation/address marker phrases found in ``text``."""
    return words_in(rules().private_person_markers, text)


def _by_entities(found: set[str], text: str) -> tuple[SensitivityLevel, str]:
    r = rules()
    if hits := found & set(r.restricted_entities):
        return SensitivityLevel.RESTRICTED, f"government ID: {sorted(hits)}"
    if hits := found - set(r.internal_entities) - set(r.not_personal):
        return SensitivityLevel.CONFIDENTIAL, f"personal data: {sorted(hits)}"
    if (names := found & set(r.internal_entities)) and markers_in(text):
        return SensitivityLevel.CONFIDENTIAL, "names of a private person (relation/address markers)"
    if names:
        return SensitivityLevel.INTERNAL, "names only"
    return SensitivityLevel.PUBLIC, "no personal data"


def missing_expected(found: set[str], document_type: DocumentType) -> list[str]:
    """Return the PII kinds this type always carries that no detector found: a likely miss, so fail closed."""
    return sorted(set(rules().expected.get(document_type, [])) - found)


def level(found: set[str], text: str, document_type: DocumentType) -> tuple[SensitivityLevel, str]:
    """Compute the strictest sensitivity level from detected PII, type expectations, and floors."""
    r = rules()
    candidates = [(*_by_entities(found, text), "found")]
    if expected := r.expected.get(document_type):
        candidates.append((*_by_entities(set(expected), ""), f"expected in every {document_type}"))
    if floor := r.minimum.get(document_type):
        candidates.append((floor, f"{document_type} minimum", "rule"))
    best, why, source = max(candidates, key=lambda c: c[0].rank)
    return best, f"{source}: {why}"
