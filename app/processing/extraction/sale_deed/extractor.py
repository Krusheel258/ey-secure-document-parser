"""Deterministic rule-based extractor and validator for Indian property sale deeds."""

import re
from functools import cache

from app.processing.extraction import amounts
from app.processing.extraction.sale_deed.schema import DeedRules, Party, SaleDeed, rules
from app.processing.privacy import pii
from app.processing.text_match import any_of, first_match, iso_date

__all__ = ["DeedRules", "Party", "SaleDeed", "check", "extract", "rules"]

NAME = r"[A-Z][a-zA-Z.]*(?:[ \t]+[A-Z][a-zA-Z.]*){0,3}"
RELATION = r"(?:[SDWC]/[o0]\.?|son\s+of|daughter\s+of|wife\s+of|care\s+of)"
REL_MAP = {"son of": "S/o", "daughter of": "D/o", "wife of": "W/o", "care of": "C/o"}
DATE = (
    r"\d{1,2}[-/.]\d{1,2}[-/.]\d{4}"
    r"|\d{1,2}(?:st|nd|rd|th)?\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*,?\s+\d{4}"
)


@cache
def _honorific() -> str:
    return rf"{any_of([*pii.rules().honorifics, *rules().english_titles])}\.?"


@cache
def _party() -> re.Pattern:
    hon = _honorific()
    return re.compile(
        rf"(?:(?i:{hon})[ \t]+)?(?P<name>{NAME}),?[ \t]+(?P<rel>(?i:{RELATION}))[ \t]+"
        rf"(?:(?i:late)[ \t]+)?(?:(?i:{hon})[ \t]+)?(?P<rel_name>{NAME})"
        rf"(?:,?\s*(?i:aged(?:\s+about)?|age\s*[:\-]?)\s*(?P<age>\d{{1,3}})[\s.,]*(?i:years?|yrs\.?)?)?",
    )


def _money(pattern: str, text: str) -> str | None:
    raw = first_match(pattern + r"[^\d\n]{0,30}?([\d,]+(?:\.\d+)?)", text)  # "Amount(Rs.) :", "(incl. …): Rs."
    value = amounts.figures(raw) if raw else None
    return str(value) if value is not None else None


def _document_number(text: str) -> str | None:
    # the deed's own number repeats (page headers, endorsement); a quoted earlier deed appears once in the recitals
    found = re.findall(r"\bDoc(?:ument)?\.?\s*No\.?\s*[:\-]?\s*([\w/-]*\d[\w/-]*)", text, re.IGNORECASE)
    return max(reversed(found), key=found.count) if found else None


def _norm_rel(raw: str) -> str:
    raw = raw.rstrip(".")
    clean = " ".join(raw.lower().split()).replace("/0", "/o")
    return REL_MAP.get(clean, raw.replace("/0", "/o"))


def _role_side(role_text: str) -> str | None:
    upper = role_text.upper()
    seller_pos = max((upper.rfind(r) for r in rules().seller_roles), default=-1)
    buyer_pos = max((upper.rfind(r) for r in rules().buyer_roles), default=-1)
    if seller_pos == -1 and buyer_pos == -1:
        return None
    return "seller" if seller_pos > buyer_pos else "buyer"


def _parties(text: str, tokens: pii.Tokens) -> tuple[list[Party], list[Party]]:
    sellers, buyers = [], []
    matches = list(_party().finditer(text))
    role_headers = any_of([*rules().seller_roles, *rules().buyer_roles])
    for i, m in enumerate(matches):
        prev_end = matches[i - 1].end() if i > 0 else 0
        end_role = text.find("hereinafter", m.end())
        nxt = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        own = text[m.end():min(nxt, end_role) if end_role != -1 else nxt]
        shared = text[m.end():end_role if end_role != -1 else nxt]
        role = text[end_role:end_role + 80] if end_role != -1 else text[max(prev_end, m.start() - 120):m.start()]
        stop_at = (
            r",?\s*(?:hereinafter|PAN\b|Aadhaa?r\b)|;|,?\s*$"  # $: `shared` already ends before "hereinafter"
            if end_role != -1
            else rf"(?:,?\s*(?:PAN\b|Aadhaa?r\b|{role_headers}\s*[:\-])|\n|$)"
        )
        address = first_match(
            rf"(?:residing at|resident of|r/o|address\s*[:\-])\s*(.+?)(?={stop_at})",
            shared, re.IGNORECASE | re.DOTALL,
        )
        address = " ".join(address.split()) if address else None
        pan = first_match(r"PAN\s*(?:No\.?)?\s*[:\-]?\s*([A-Z]{5}\d{4}[A-Z])", own)
        aadhaar = first_match(r"Aadhaa?r\s*(?:No\.?)?\s*[:\-]?\s*(\d{4}\s*\d{4}\s*\d{4})", own)
        aadhaar = " ".join(aadhaar.split()) if aadhaar else None
        age_raw = m.group("age")
        party = Party(
            name=tokens("PERSON", m["name"]),
            relationship=f"{_norm_rel(m['rel'])} {tokens('PERSON', m['rel_name'])}",
            age=int(age_raw) if age_raw else None,
            address=tokens("ADDRESS", address) if address else None,
            pan=pii.mask_value("IN_PAN", pan, tokens) if pan else None,
            aadhaar=pii.mask_value("IN_AADHAAR", aadhaar, tokens) if aadhaar else None,
        )
        side = _role_side(role)
        if side == "seller":
            sellers.append(party)
        elif side == "buyer":
            buyers.append(party)
    return sellers, buyers


def _property(text: str, tokens: pii.Tokens) -> dict[str, str | None]:
    unit = any_of(rules().land_units, regex=True)
    raw = {
        "survey_number": first_match(r"(?:Survey|Sy\.?|S\.)\s*No\.?\s*[:\-]?\s*(\d+[A-Z]?(?:[/-][\dA-Z]+)*)\b", text),
        "plot_number": first_match(r"Plot\s*No\.?\s*[:\-]?\s*([\w/-]+)", text),
        "extent": first_match(
            rf"(?:Extent|extent\s+of|measuring|admeasuring)\s*[:\-]?\s*(?:measuring\s+)?([\d.,]+\s*{unit}(?:\s+[\d.]+\s*{unit})?)",
            text),
        "village": first_match(r"Village\s*[:\-]?\s*([A-Z][\w ]+?)(?=,|\n|$)", text, 0),
        "taluk": first_match(r"Taluk\s*[:\-]?\s*([A-Z][\w ]+?)(?=,|\n|$)", text, 0),
        "district": first_match(r"District\s*[:\-]?\s*([A-Z][\w ]+?)(?=,|\n|$)", text, 0),
    }
    entity = {
        "survey_number": "SURVEY_NUMBER",
        "plot_number": "SURVEY_NUMBER",
        "village": "LOCATION",
        "taluk": "LOCATION",
        "district": "LOCATION",
    }
    return {k: tokens(entity[k], v) if v and k in entity else v for k, v in raw.items()}


def _boundaries(text: str, tokens: pii.Tokens) -> dict[str, str | None]:
    out = {}
    for side in ("North", "South", "East", "West"):
        value = first_match(rf"{side}\s*(?:by)?\s*[:\-]\s*([^\n]+)", text)
        out[side.lower()] = pii.redact_text(value, tokens)[0] if value else None
    return out


def _witnesses(text: str, tokens: pii.Tokens) -> list[str]:
    block = text[text.upper().rfind("WITNESSES"):] if "WITNESSES" in text.upper() else ""
    names = re.findall(rf"^\s*\d+[.)]\s*(?:{_honorific()}\s+)?({NAME})", block, re.MULTILINE)
    return [tokens("PERSON", n) for n in names]


def check(deed: SaleDeed) -> tuple[list[str], list[str]]:
    """Validate consideration consistency and completeness of deed parties."""
    errors, warnings = [], []
    if deed.sale_consideration_in_words and deed.sale_consideration is not None:
        in_words = amounts.words_to_number(deed.sale_consideration_in_words)
        amount = amounts.figures(deed.sale_consideration)
        if in_words is None:
            warnings.append("sale_consideration_in_words could not be read as a number")
        elif amount is not None and in_words != int(amount):
            errors.append(f"sale_consideration {amount} ≠ amount in words ({in_words})")
    if not deed.sellers or not deed.buyers:
        warnings.append(f"found {len(deed.sellers)} seller(s) and {len(deed.buyers)} buyer(s)")
    return errors, warnings


def extract(text: str, tokens: pii.Tokens) -> tuple[dict, list[dict]]:
    """Extract parties, property details, amounts, and witnesses with PII tokenized."""
    sellers, buyers = _parties(text, tokens)
    figures = first_match(
        r"(?:sum of|consideration of|sale\s+consideration|sale\s+price|total\s+consideration)"
        r"\s*[:\-]?\s*(?:Rs\.?|₹|INR)\s*([\d,]+(?:\.\d+)?)",
        text,
    )
    words = first_match(r"\(\s*Rupees\s+(.+?)\s+only\s*\)", text, re.IGNORECASE | re.DOTALL)
    if not words:
        words = first_match(r"\bRupees\s+([A-Za-z\s-]+?)\s+only\b", text, re.IGNORECASE)
    amount = amounts.figures(figures) if figures else None
    reg_date = (
        first_match(rf"Sub-Registrar,?\s*[\w ]*?\s+on\s+({DATE})", text)
        or first_match(rf"(?:Date\s+of\s+Registration|Registered\s+on|executed\s+on)\s*[:\-]?\s*({DATE})", text)
        or first_match(rf"Registered\b[^\n]{{0,60}}?\bon\s+({DATE})", text)
    )
    sro = (
        first_match(r"Office of the Sub-Registrar,?\s*([A-Z][\w ]+?)(?=\s+on\b|,|\n)", text)
        or first_match(r"(?:Sub-Registrar\s+Office|SRO)\s*[:\-]?\s*([A-Z][\w ]+?)(?=\s+on\b|,|\n)", text)
    )
    deed = SaleDeed(
        document_number=_document_number(text),
        registration_date=iso_date(reg_date),
        sub_registrar_office=sro,
        sellers=sellers,
        buyers=buyers,
        property_description=_property(text, tokens),
        boundaries=_boundaries(text, tokens),
        sale_consideration=str(amount) if amount is not None else None,
        sale_consideration_in_words=" ".join(words.split()) if words else None,
        stamp_duty=_money(r"Stamp\s*Duty(?:\s*Paid)?", text),
        registration_fee=_money(r"Registration\s*Fees?(?:\s*Paid)?", text),
        witnesses=_witnesses(text, tokens),
    )
    errors, warnings = check(deed)
    trace = [
        {"stage": "extract_fields", "method": "rules (deed sentence shapes + labels)", "llm_used": False,
         "sellers": len(sellers), "buyers": len(buyers), "witnesses": len(deed.witnesses)},
        {"stage": "validate", "errors": len(errors)},
    ]
    return {"extracted_fields": deed.model_dump(mode="json"), "validation_errors": errors, "warnings": warnings}, trace
