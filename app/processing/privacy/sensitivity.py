"""How sensitive is this document? Decided by WHAT PII was found in it (sensitivity.yaml), then raised to the
type's minimum (a safety net for detector misses). Used by every file type: documents and structured files."""
import re
from functools import cache
from pathlib import Path

import yaml

LEVELS = ["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"]


@cache
def rules() -> dict:
    return yaml.safe_load((Path(__file__).parent / "sensitivity.yaml").read_text())


def markers_in(text: str) -> list[str]:
    """Whole words only: "lien" must not match inside "client"."""
    return [m for m in rules()["private_person_markers"]
            if re.search(rf"(?<!\w){re.escape(m)}(?!\w)", text, re.IGNORECASE)]


def level(found: set[str], text: str, document_type: str) -> tuple[str, str]:
    """(level, why). `found` = entity types detected anywhere in the document."""
    r = rules()
    if hits := found & set(r["restricted_entities"]):
        by_data, why = "RESTRICTED", f"government ID found: {sorted(hits)}"
    elif hits := found - set(r["internal_entities"]) - set(r["not_personal"]):
        by_data, why = "CONFIDENTIAL", f"personal data found: {sorted(hits)}"
    elif (names := found & set(r["internal_entities"])) and markers_in(text):
        by_data, why = "CONFIDENTIAL", "names of a private person (relation/address markers)"
    elif names:
        by_data, why = "INTERNAL", "names only"
    else:
        by_data, why = "PUBLIC", "no personal data found"
    floor = r["minimum"].get(document_type, "PUBLIC")
    if LEVELS.index(floor) > LEVELS.index(by_data):
        return floor, f"{why}; raised to the {document_type} minimum"
    return by_data, why
