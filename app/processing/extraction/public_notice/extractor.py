"""Public notice fields (§4.3): title, issuing authority, date, reference number by rules; the short summary is
the one thing rules can't write, so it comes from the LLM step (pipeline), which may also fill a field rules missed."""
import re
from functools import cache

from app.core.rules import Rules, load

DATE = (r"\b\d{1,2}[-/.]\d{1,2}[-/.]\d{4}\b"
        r"|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*,?\s+\d{4}\b"
        r"|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}\b")
REFERENCE = r"((?:S\.O\.|G\.S\.R\.)\s*\d+\s*\(E\)|(?:F\.\s*No\.|Ref\.?\s*No\.?|No\.)\s*[:\-]?\s*[\w/().-]*\d[\w/().-]*)"


class NoticeRules(Rules):
    titles: list[str]
    authority_starts: list[str]
    authority_contains: list[str]
    not_authority: list[str]


def rules() -> NoticeRules:
    return load("extraction/public_notice/rules.yaml", NoticeRules)


def _any(words: list[str]) -> str:
    return "|".join(map(re.escape, words))


@cache
def _patterns() -> tuple[str, str]:
    r = rules()
    title = rf"^\s*({_any(r.titles)})\b.*$"
    # a numbered sentence ("2. This issues with the approval of competent authority") is never the authority
    authority = (rf"^\s*(?!{_any(r.not_authority)}|\d|\()((?:{_any(r.authority_starts)})[^\n]*"
                 rf"|[^\n]*(?:{_any(r.authority_contains)})[^\n]*)$")
    return title, authority


def _first(pattern: str, text: str, flags=re.IGNORECASE | re.MULTILINE) -> str | None:
    m = re.search(pattern, text, flags)
    return " ".join(m.group(1 if m.groups() else 0).split()).strip(" ,.;:-") if m else None


def extract(text: str, tokens) -> tuple[dict, list[dict]]:
    titles, authority = _patterns()
    fields = {
        "title": _first(titles, text) or next((line.strip() for line in text.splitlines() if line.strip()), None),
        "issuing_authority": _first(authority, text),
        "date": _first(DATE, text),
        "reference_number": _first(REFERENCE, text),
        "summary": None,  # LLM step
    }
    found = sum(v is not None for v in fields.values())
    return ({"extracted_fields": fields, "validation_errors": [], "warnings": []},
            [{"stage": "extract_fields", "method": "rules (headings, dates, reference patterns)", "found": found}])
