"""Sale deed fields by rules (brief §4.3). A deed is RESTRICTED, so no external LLM: labels and sentence shapes
that Indian deeds share ("Sri X, S/o Y, aged about Z years, residing at …, hereinafter called the VENDOR").
PII values are tokenized here; Aadhaar is masked and never vaulted; the age and the extent stay readable."""
import re
from functools import cache

from pydantic import BaseModel

from app.core.rules import Rules, load
from app.processing.extraction import amounts
from app.processing.privacy import pii
from app.processing.text_match import any_of, first_match

NAME = r"[A-Z][A-Za-z.]*(?:\s+[A-Z][A-Za-z.]*){0,3}"


class DeedRules(Rules):
    english_titles: list[str]
    seller_roles: list[str]
    buyer_roles: list[str]
    land_units: list[str]


def rules() -> DeedRules:
    return load("extraction/sale_deed/rules.yaml", DeedRules)


@cache
def _honorific() -> str:
    return rf"{any_of([*pii.rules().honorifics, *rules().english_titles])}\.?"


@cache
def _party() -> re.Pattern:
    """ "Sri X, S/o Y, aged about Z years": the sentence every Indian deed introduces a party with."""
    hon = _honorific()
    return re.compile(rf"{hon}\s+(?P<name>{NAME}),?\s+(?P<rel>[SDWC]/o)\s+(?:{hon}\s+)?(?P<rel_name>{NAME}),?\s+"
                      rf"aged\s+(?:about\s+)?(?P<age>\d{{1,3}})[\s.,]*years")


class Party(BaseModel):
    name: str | None
    relationship: str | None  # "S/o <PERSON_2>"
    age: int | None
    address: str | None
    pan: str | None
    aadhaar: str | None


class SaleDeed(BaseModel):
    document_number: str | None
    registration_date: str | None
    sub_registrar_office: str | None
    sellers: list[Party]
    buyers: list[Party]
    property_description: dict[str, str | None]
    boundaries: dict[str, str | None]
    sale_consideration: str | None  # figures, as a decimal string
    sale_consideration_in_words: str | None
    stamp_duty: str | None
    registration_fee: str | None
    witnesses: list[str]


def _money(pattern: str, text: str) -> str | None:
    raw = first_match(pattern + r"\s*[:\-]?\s*(?:Rs\.?|₹|INR)\s*([\d,]+(?:\.\d+)?)", text)
    value = amounts.figures(raw) if raw else None
    return str(value) if value is not None else None


def _parties(text: str, tokens: pii.Tokens) -> tuple[list[Party], list[Party]]:
    """Each party's own PAN/Aadhaar sit between its name and the next party; an address may be shared
    ("both residing at …"), so it is the first one after the party, up to its "hereinafter … called the ROLE"."""
    sellers, buyers = [], []
    matches = list(_party().finditer(text))
    for i, m in enumerate(matches):
        end_role = text.find("hereinafter", m.end())
        nxt = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        own = text[m.end():min(nxt, end_role) if end_role != -1 else nxt]
        shared = text[m.end():end_role if end_role != -1 else nxt]
        role = text[end_role:end_role + 60].upper() if end_role != -1 else ""
        address = first_match(r"residing at\s+(.+?)(?=,?\s*hereinafter|$)", shared, re.IGNORECASE | re.DOTALL)
        address = " ".join(address.split()) if address else None
        pan = first_match(r"PAN\s*(?:No\.?)?\s*[:\-]?\s*([A-Z]{5}\d{4}[A-Z])", own)
        aadhaar = first_match(r"Aadhaa?r\s*(?:No\.?)?\s*[:\-]?\s*(\d{4}\s*\d{4}\s*\d{4})", own)
        aadhaar = " ".join(aadhaar.split()) if aadhaar else None  # a number wrapped over two lines reads as one
        party = Party(
            name=tokens("PERSON", m["name"]),
            relationship=f"{m['rel']} {tokens('PERSON', m['rel_name'])}",
            age=int(m["age"]),
            address=tokens("ADDRESS", address) if address else None,
            pan=pii.mask_value("IN_PAN", pan, tokens) if pan else None,
            aadhaar=pii.mask_value("IN_AADHAAR", aadhaar, tokens) if aadhaar else None,
        )
        if any(r in role for r in rules().seller_roles):
            sellers.append(party)
        elif any(r in role for r in rules().buyer_roles):
            buyers.append(party)
    return sellers, buyers


def _property(text: str, tokens: pii.Tokens) -> dict[str, str | None]:
    unit = any_of(rules().land_units, regex=True)
    raw = {
        "survey_number": first_match(r"(?:Survey|Sy\.?|S\.)\s*No\.?\s*[:\-]?\s*(\d+(?:[/-]\d+[A-Z]?)*)", text),
        "plot_number": first_match(r"Plot\s*No\.?\s*[:\-]?\s*([\w/-]+)", text),
        "extent": first_match(rf"Extent\s*[:\-]?\s*(?:measuring\s+)?([\d.,]+\s*{unit}(?:\s+[\d.]+\s*{unit})?)", text),
        "village": first_match(r"Village\s*[:\-]?\s*([A-Z][\w ]+?)(?=,|\n|$)", text, 0),
        "taluk": first_match(r"Taluk\s*[:\-]?\s*([A-Z][\w ]+?)(?=,|\n|$)", text, 0),
        "district": first_match(r"District\s*[:\-]?\s*([A-Z][\w ]+?)(?=,|\n|$)", text, 0),
    }
    entity = {"survey_number": "SURVEY_NUMBER", "plot_number": "SURVEY_NUMBER", "village": "LOCATION",
              "taluk": "LOCATION", "district": "LOCATION"}
    # property_description is a protected field: every part tokenized except the extent (a size is not an identifier)
    return {k: tokens(entity[k], v) if v and k in entity else v for k, v in raw.items()}


def _boundaries(text: str, tokens: pii.Tokens) -> dict[str, str | None]:
    """Not a protected field, but a boundary often names a neighbour ("Land of Thiru Murugan"):
    names inside are tokenized."""
    out = {}
    for side in ("North", "South", "East", "West"):
        value = first_match(rf"{side}\s*(?:by)?\s*[:\-]\s*([^\n]+)", text)
        out[side.lower()] = pii.redact_text(value, tokens)[0] if value else None
    return out


def _witnesses(text: str, tokens: pii.Tokens) -> list[str]:
    block = text[text.upper().find("WITNESSES"):] if "WITNESSES" in text.upper() else ""
    names = re.findall(rf"^\s*\d+\.\s*(?:{_honorific()}\s+)?({NAME})", block, re.MULTILINE)
    return [tokens("PERSON", n) for n in names]  # names only (brief §4.3)


def extract(text: str, tokens: pii.Tokens) -> tuple[dict, list[dict]]:
    sellers, buyers = _parties(text, tokens)
    figures = first_match(r"(?:sum of|consideration of)\s*(?:Rs\.?|₹)\s*([\d,]+(?:\.\d+)?)", text)
    words = first_match(r"\(\s*Rupees\s+(.+?)\s+only\s*\)", text, re.IGNORECASE | re.DOTALL)
    amount = amounts.figures(figures) if figures else None
    deed = SaleDeed(
        document_number=first_match(r"Document\s*No\.?\s*[:\-]?\s*([\w/-]+)", text),
        registration_date=first_match(r"Sub-Registrar,?\s*[\w ]*?\s+on\s+(\d{1,2}[-/.]\d{1,2}[-/.]\d{4})", text),
        sub_registrar_office=first_match(r"Office of the Sub-Registrar,?\s*([A-Z][\w ]+?)(?=\s+on\b|,|\n)", text),
        sellers=sellers, buyers=buyers,
        property_description=_property(text, tokens),
        boundaries=_boundaries(text, tokens),
        sale_consideration=str(amount) if amount is not None else None,
        sale_consideration_in_words=" ".join(words.split()) if words else None,
        stamp_duty=_money(r"Stamp\s*Duty(?:\s*Paid)?", text),
        registration_fee=_money(r"Registration\s*Fees?(?:\s*Paid)?", text),
        witnesses=_witnesses(text, tokens),
    )
    errors, warnings = [], []
    if words and amount is not None:
        in_words = amounts.words_to_number(words)
        if in_words is None:
            warnings.append("sale_consideration_in_words could not be read as a number")
        elif in_words != int(amount):
            errors.append(f"sale_consideration {amount} ≠ amount in words ({in_words})")
    if not sellers or not buyers:
        warnings.append(f"found {len(sellers)} seller(s) and {len(buyers)} buyer(s)")
    trace = [{"stage": "extract_fields", "method": "rules (deed sentence shapes + labels)", "llm_used": False,
              "sellers": len(sellers), "buyers": len(buyers), "witnesses": len(deed.witnesses)},
             {"stage": "validate", "errors": len(errors)}]
    return {"extracted_fields": deed.model_dump(mode="json"), "validation_errors": errors,
            "warnings": warnings}, trace
