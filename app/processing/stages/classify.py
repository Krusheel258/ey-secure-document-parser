"""Which kind of document is this? Local rules only: no LLM sees a document before we know how sensitive it is."""
import re
from functools import cache
from pathlib import Path

import yaml

from app.processing.stages import eb_bill, pii

CONFIG = Path(__file__).parent.parent / "templates" / "classify.yaml"
TITLE_LINES = 5
PRIVATE_PII = {"IN_AADHAAR", "IN_PAN", "PHONE_NUMBER", "EMAIL_ADDRESS"}  # names/places alone: a gazette names officers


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
    if template := eb_bill.match_template(text):
        return "EB_BILL", f"board name found ({template['board']})"
    title = "\n".join([line for line in text.splitlines() if line.strip()][:TITLE_LINES])
    # the title decides first: a title-verification notice also says "sale deed" and "purchaser" in its body;
    # only title phrases count there, else a one-word heading ("Vendor") would decide
    first = min(((m.start(), name, t) for name, spec in types().items() for t in spec["titles"]
                 if (m := _at(t, title))), default=None)
    if first:  # earliest title phrase wins: a stamp-paper line may come before "SALE DEED"
        return first[1], f"title says {first[2]!r}"
    for name, spec in types().items():
        if len(hits := _found(spec["keywords"], text)) >= spec["min_hits"]:
            return name, f"{len(hits)} keywords (needs {spec['min_hits']})"
    return "UNKNOWN", "no type matched"


def sensitivity(document_type: str, text: str, pii_hits: dict[str, int]) -> str:
    """Unknown content may hold anything: CONFIDENTIAL until we know (fail safe)."""
    if document_type == "EB_BILL" or document_type not in types():
        return "CONFIDENTIAL"
    spec = types()[document_type]
    if spec["sensitivity"] == "PUBLIC" and (PRIVATE_PII & pii_hits.keys() or _found(spec.get("private_if_any", []), text)):
        return "CONFIDENTIAL"
    return spec["sensitivity"]


def process(pages: list[str], method: str, tokens: pii.Tokens) -> tuple[dict, dict[str, str]]:
    """Classify, then route: EB bills to their field extractor; other types (fields come in later loop-4 steps)
    get the full text redacted. Returns (result with tokens, token → original for the vault)."""
    text = "\n".join(pages)
    document_type, rule = classify(text)
    if document_type == "EB_BILL":
        return eb_bill.process(pages, method, tokens)
    redacted, hits = pii.redact_pages(pages, tokens)
    level = sensitivity(document_type, text, hits)
    trace = [{"stage": "extract_text", "method": method, "pages": len(pages), "chars": len(text.strip())},
             {"stage": "classify", "document_type": document_type, "rule": rule, "sensitivity": level},
             {"stage": "redact_text", "hits": dict(hits)}]
    warnings = [] if document_type != "UNKNOWN" else [rule]
    return {"document_type": document_type, "sensitivity": level, "warnings": warnings,
            "redacted_text": redacted, "processing_trace": trace}, tokens.originals
