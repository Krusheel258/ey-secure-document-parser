"""Which kind of document is this? Local rules only: no LLM sees a document before we know how sensitive it is."""
import re
from functools import cache
from pathlib import Path

import yaml

from app.processing.extraction.electricity_bill import extractor as electricity_bill
from app.processing.privacy import pii

CONFIG = Path(__file__).parent / "rules.yaml"
TITLE_LINES = 5
PRIVATE_PII = {"IN_AADHAAR", "IN_PAN", "PHONE_NUMBER", "EMAIL_ADDRESS"}  # a name alone isn't enough: gazettes name officers;
# a private person is recognised by the markers in rules.yaml (S/o, residing at, changed my name…)


@cache
def types() -> dict[str, dict]:
    return yaml.safe_load(CONFIG.read_text())["types"]


def _at(keyword: str, text: str) -> re.Match | None:
    """Whole words only: "lien" must not match inside "client"."""
    return re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", text, re.IGNORECASE)


def _found(keywords: list[str], text: str) -> set[str]:
    return {k for k in keywords if _at(k, text)}


def classify(text: str) -> tuple[str, str]:
    """(document_type, the rule that decided it)."""
    if not text.strip():
        return "UNKNOWN", "no text found, even with OCR"
    title = "\n".join([line for line in text.splitlines() if line.strip()][:TITLE_LINES])
    # the title decides first: a title-verification notice also says "sale deed" and "purchaser" in its body,
    # and a Karnataka deed says "BESCOM electricity connection"; only title phrases count there, else a
    # one-word heading ("Vendor") would decide
    first = min(((m.start(), name, t) for name, spec in types().items() for t in spec["titles"]
                 if (m := _at(t, title))), default=None)
    if first:  # earliest title phrase wins: a stamp-paper line may come before "SALE DEED"
        return first[1], f"title says {first[2]!r}"
    if template := electricity_bill.match_template(text):
        return "EB_BILL", f"board name found ({template['board']})"
    for name, spec in types().items():
        if len(hits := _found(spec["keywords"], text)) >= spec["min_hits"]:
            return name, f"{len(hits)} keywords (needs {spec['min_hits']})"
    return "UNKNOWN", "no type matched"


def sensitivity(document_type: str, text: str, pii_hits: dict[str, int]) -> str:
    """Unknown content may hold anything: CONFIDENTIAL until we know (fail safe)."""
    if document_type == "EB_BILL" or document_type not in types():
        return "CONFIDENTIAL"
    spec = types()[document_type]
    if spec["sensitivity"] == "PUBLIC" and (PRIVATE_PII & pii_hits.keys() or _found(spec.get("private_person_markers", []), text)):
        return "CONFIDENTIAL"
    return spec["sensitivity"]

