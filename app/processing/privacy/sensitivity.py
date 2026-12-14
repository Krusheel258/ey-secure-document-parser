"""How sensitive is this document? Decided by WHAT PII was found in it (sensitivity.yaml), then raised to the
type's minimum (a safety net for detector misses). Used by every file type: documents and structured files."""
import re
from typing import Literal

from app.core.rules import Rules, load

LEVELS = ["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"]
Level = Literal["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"]


class SensitivityRules(Rules):
    restricted_entities: list[str]
    internal_entities: list[str]
    not_personal: list[str]
    private_person_markers: list[str]
    expected: dict[str, list[str]]
    minimum: dict[str, Level]


def rules() -> SensitivityRules:
    return load("privacy/sensitivity.yaml", SensitivityRules)


def markers_in(text: str) -> list[str]:
    """Whole words only: "lien" must not match inside "client"."""
    return [m for m in rules().private_person_markers
            if re.search(rf"(?<!\w){re.escape(m)}(?!\w)", text, re.IGNORECASE)]


def _by_entities(found: set[str], text: str) -> tuple[str, str]:
    r = rules()
    if hits := found & set(r.restricted_entities):
        return "RESTRICTED", f"government ID: {sorted(hits)}"
    if hits := found - set(r.internal_entities) - set(r.not_personal):
        return "CONFIDENTIAL", f"personal data: {sorted(hits)}"
    if (names := found & set(r.internal_entities)) and markers_in(text):
        return "CONFIDENTIAL", "names of a private person (relation/address markers)"
    if names:
        return "INTERNAL", "names only"
    return "PUBLIC", "no personal data"


def level(found: set[str], text: str, document_type: str) -> tuple[str, str]:
    """(level, why). The stricter of: what was FOUND in the document, what its type is EXPECTED to carry
    (a detector miss can't lower it), and the type's minimum."""
    r = rules()
    candidates = [(*_by_entities(found, text), "found")]
    if expected := r.expected.get(document_type):
        candidates.append((*_by_entities(set(expected), ""), f"expected in every {document_type}"))
    if floor := r.minimum.get(document_type):
        candidates.append((floor, f"{document_type} minimum", "rule"))
    best, why, source = max(candidates, key=lambda c: LEVELS.index(c[0]))
    return best, f"{source}: {why}"
