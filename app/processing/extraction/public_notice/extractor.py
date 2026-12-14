"""Rule-based metadata extractor for public notices and gazette notifications."""

import re
from functools import cache

from app.core.rules import Rules, load
from app.processing.privacy import pii
from app.processing.text_match import any_of, first_match

DATE = (r"\b\d{1,2}[-/.]\d{1,2}[-/.]\d{4}\b"
        r"|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*,?\s+\d{4}\b"
        r"|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}\b")
LABELED_DATE = rf"(?:Dated|Date)\s*[:\-]?\s*({DATE})"
REFERENCE = (
    r"((?:S\.O\.|G\.S\.R\.)\s*\d+\s*\(E\)"
    r"|(?:F\.\s*No\.|Ref\.?\s*No\.?|Notification\s+No\.|Order\s+No\.|Circular\s+No\.|O\.M\.\s+No\.)"
    r"\s*[:\-]?\s*[\w/().-]*\d[\w/().-]*)"
)
HEADER_LINES = 20


class NoticeRules(Rules):
    """Heading and authority vocabulary loaded from ``public_notice/rules.yaml``."""

    titles: list[str]
    authority_starts: list[str]
    authority_contains: list[str]
    not_authority: list[str]


def rules() -> NoticeRules:
    """Load public notice extraction rules."""
    return load("extraction/public_notice/rules.yaml", NoticeRules)


@cache
def _patterns() -> tuple[str, str]:
    r = rules()
    title = rf"^[ \t]*({any_of(r.titles)})\b.*$"
    # Check negative lookahead at line start before leading spaces so regex backtracking cannot bypass it.
    authority = (rf"^(?![ \t]*(?:{any_of(r.not_authority)}|\d|\())[ \t]*({any_of(r.authority_starts)}[^\n]*"
                 rf"|[^\n]*{any_of(r.authority_contains)}[^\n]*)$")
    return title, authority


def _first_line(pattern: str, text: str) -> str | None:
    return first_match(pattern, text, re.IGNORECASE | re.MULTILINE)


def extract(text: str, tokens: pii.Tokens) -> tuple[dict, list[dict]]:
    """Extract title, authority, date, and reference number; leave summary for LLM assist."""
    titles, authority = _patterns()
    header = "\n".join([line for line in text.splitlines() if line.strip()][:HEADER_LINES])
    date = (
        _first_line(LABELED_DATE, header)
        or _first_line(DATE, header)
        or _first_line(LABELED_DATE, text)
        or _first_line(DATE, text)
    )
    reference = _first_line(REFERENCE, header) or _first_line(REFERENCE, text)
    fields = {
        "title": _first_line(titles, text) or next((line.strip() for line in text.splitlines() if line.strip()), None),
        "issuing_authority": _first_line(authority, header) or _first_line(authority, text),
        "date": date,
        "reference_number": reference,
        "summary": None,  # LLM step
    }
    found = sum(v is not None for v in fields.values())
    return ({"extracted_fields": fields, "validation_errors": [], "warnings": []},
            [{"stage": "extract_fields", "method": "rules (headings, dates, reference patterns)", "found": found}])
