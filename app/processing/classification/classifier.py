"""Which kind of document is this? It decides which fields to extract, not how sensitive the document is
(that comes from the data: privacy/sensitivity.py). Local rules only: no LLM sees a document before we know."""
import re

from app.core.rules import Rules, load
from app.processing.extraction.electricity_bill import extractor as electricity_bill

TITLE_LINES = 5  # the heading: first non-empty lines (stamp-paper lines can come before "SALE DEED")


class TypeRule(Rules):
    min_hits: int
    titles: list[str]
    keywords: list[str]


class ClassificationRules(Rules):
    types: dict[str, TypeRule]


def rules() -> ClassificationRules:
    return load("classification/rules.yaml", ClassificationRules)


def _at(keyword: str, text: str) -> re.Match | None:
    """Whole words only: "lien" must not match inside "client"."""
    return re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", text, re.IGNORECASE)


def _found(keywords: list[str], text: str) -> set[str]:
    return {k for k in keywords if _at(k, text)}


def classify(text: str) -> tuple[str, str]:
    """(document_type, why). Phase by phase, see rules.yaml: content confirms → heading agrees → tie = UNKNOWN."""
    if not text.strip():
        return "UNKNOWN", "no text found, even with OCR"
    heading = "\n".join([line for line in text.splitlines() if line.strip()][:TITLE_LINES])
    boards = [name for t in electricity_bill.templates() for name in t.match_any]
    confirmed = {}  # type → (its own words found, heading phrases found)
    for name, spec in rules().types.items():
        content = _found(spec.keywords, text)  # phase 1: the whole text must carry the type's own words
        if len(content) >= spec.min_hits:
            titles = spec.titles + (boards if name == "EB_BILL" else [])
            confirmed[name] = (content, _found(titles, heading))
    if not confirmed:
        return "UNKNOWN", "no type has enough of its own words"
    with_heading = {n: c for n, c in confirmed.items() if c[1]}  # phase 2: heading agrees
    if len(with_heading) > 1:  # a short notice can say "sale deed" on line 2: the earliest heading is the title
        first = min(with_heading, key=lambda n: min(_at(h, heading).start() for h in with_heading[n][1]))
        with_heading = {first: with_heading[first]}
    pool = with_heading or confirmed
    if len(pool) > 1:  # phase 3
        return "UNKNOWN", f"tie between {sorted(pool)}: both confirmed by content"
    name, (content, heading_hits) = next(iter(pool.items()))
    why = f"{len(content)} of its words"
    return name, why + (f" + heading {min(heading_hits)!r}" if heading_hits else ", no heading")
