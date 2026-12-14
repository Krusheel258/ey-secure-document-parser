"""How sensitive is this document? Decided by WHAT PII was found in it (sensitivity.yaml), then raised to the
type's minimum (a safety net for detector misses). Used by every file type: documents and structured files."""
from app.core.rules import Rules, load
from app.domain.document import DocumentType, SensitivityLevel
from app.processing.text_match import words_in


class SensitivityRules(Rules):
    restricted_entities: list[str]
    internal_entities: list[str]
    not_personal: list[str]
    private_person_markers: list[str]
    expected: dict[DocumentType, list[str]]
    minimum: dict[DocumentType, SensitivityLevel]


def rules() -> SensitivityRules:
    return load("privacy/sensitivity.yaml", SensitivityRules)


def markers_in(text: str) -> list[str]:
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


def level(found: set[str], text: str, document_type: DocumentType) -> tuple[SensitivityLevel, str]:
    """(level, why). The stricter of: what was FOUND in the document, what its type is EXPECTED to carry
    (a detector miss can't lower it), and the type's minimum."""
    r = rules()
    candidates = [(*_by_entities(found, text), "found")]
    if expected := r.expected.get(document_type):
        candidates.append((*_by_entities(set(expected), ""), f"expected in every {document_type}"))
    if floor := r.minimum.get(document_type):
        candidates.append((floor, f"{document_type} minimum", "rule"))
    best, why, source = max(candidates, key=lambda c: c[0].rank)
    return best, f"{source}: {why}"
