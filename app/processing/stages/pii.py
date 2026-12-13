"""PII detection + masking, shared by every document type.
Detection = Presidio recognizers (regex + checksum + context) and spaCy NER for names/places.
Masking = one policy table: entity type → how its value is shown in the output."""

import re
from collections import Counter
from collections.abc import Callable
from functools import cache

from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
from presidio_analyzer.predefined_recognizers import InAadhaarRecognizer, InPanRecognizer
from presidio_anonymizer import AnonymizerEngine, OperatorConfig


def _last4(value: str) -> str:
    return "X" * max(len(value) - 4, 0) + value[-4:]


def _aadhaar(value: str) -> str:
    return "XXXX-XXXX-" + re.sub(r"\D", "", value)[-4:]


# The one masking policy. The tokens + vault iteration changes rows here (PERSON → <PERSON_1>), nothing else.
POLICY: dict[str, Callable[[str], str]] = {
    "PERSON": lambda v: "<PERSON>",
    "LOCATION": lambda v: "<LOCATION>",
    "EMAIL_ADDRESS": lambda v: "<EMAIL_ADDRESS>",
    "IN_AADHAAR": _aadhaar,  # last 4 only; the full number is never kept (D12)
    "IN_PAN": _last4,
    "PHONE_NUMBER": _last4,
    "ACCOUNT_NUMBER": _last4,  # bank account / electricity consumer no.: found by column header only
    "ID_NUMBER": _last4,  # a column of long numbers with no telling header: phone, Aadhaar, account… all keep last 4
    # counted, not masked: an IFSC names a bank branch and a pincode an area of thousands of people;
    # neither identifies a person on its own (DPDP Act s.2(t)), see docs/ASSUMPTIONS.md
    "IFSC": lambda v: v,
    "IN_PINCODE": lambda v: v,
}

# Only these are asked of Presidio: its US/UK recognizers otherwise report an Indian mobile as a UK NHS number.
ENTITIES = ["PERSON", "LOCATION", "EMAIL_ADDRESS", "IN_AADHAAR", "IN_PAN", "PHONE_NUMBER", "IFSC"]

# Column header words → entity. Used after the data: to name an ID column, or when the data found nothing.
HEADER_HINTS = {
    "aadhaar": "IN_AADHAAR", "aadhar": "IN_AADHAAR", "uid": "IN_AADHAAR",
    "pan": "IN_PAN",
    "phone": "PHONE_NUMBER", "mobile": "PHONE_NUMBER", "contact": "PHONE_NUMBER",
    "email": "EMAIL_ADDRESS", "mail": "EMAIL_ADDRESS",
    "address": "LOCATION", "addr": "LOCATION",
    "account": "ACCOUNT_NUMBER", "acct": "ACCOUNT_NUMBER", "consumer": "ACCOUNT_NUMBER",
    "ifsc": "IFSC",
    "pincode": "IN_PINCODE", "pin": "IN_PINCODE", "postal": "IN_PINCODE", "zip": "IN_PINCODE",
}
NOT_A_PERSON = {"bank", "branch", "company", "product", "file", "scheme", "board"}

NUMBER_ENTITIES = {"IN_AADHAAR", "PHONE_NUMBER", "ACCOUNT_NUMBER"}  # header names that may label an ID column
ID_DIGITS = 8  # phone 10, Aadhaar 12, account 9-18; amounts, units and pincodes (6) are shorter
VOTE_SAMPLE = 50  # values checked per column
VOTE_SHARE = 0.5  # share of sampled values that must agree for the whole column to count as PII


@cache
def analyzer() -> AnalyzerEngine:
    """Built once per process: loading spaCy en_core_web_lg takes seconds and ~600 MB (D22)."""
    engine = AnalyzerEngine()  # default NLP engine = spaCy en_core_web_lg
    engine.registry.add_recognizer(InAadhaarRecognizer())  # regex + Verhoeff checksum; off by default
    engine.registry.add_recognizer(InPanRecognizer())  # off by default
    engine.registry.add_recognizer(PatternRecognizer(
        supported_entity="IFSC", patterns=[Pattern("ifsc", r"\b[A-Z]{4}0[A-Z0-9]{6}\b", 0.6)]))
    return engine


@cache
def _anonymizer() -> AnonymizerEngine:
    return AnonymizerEngine()


_OPERATORS = {e: OperatorConfig("custom", {"lambda": fn}) for e, fn in POLICY.items()}


def entity_from_header(header: str) -> str | None:
    words = set(re.split(r"[^a-z]+", header.lower()))
    if words & {"name", "person"}:  # "account_holder_name" is a person, "bank_name" is not
        return None if words & NOT_A_PERSON else "PERSON"
    return next((HEADER_HINTS[w] for w in words if w in HEADER_HINTS), None)


def _sample(values: list[str]) -> list[str]:
    return [v for v in values if v.strip()][:VOTE_SAMPLE]


def entity_from_numbers(values: list[str]) -> str | None:
    """Cheap check, no model: most values are long digit strings → an ID column (phone, Aadhaar, account no.)."""
    sample = _sample(values)
    ids = sum(1 for v in sample if (d := re.sub(r"[\s+-]", "", v)).isdigit() and len(d) >= ID_DIGITS)
    return "ID_NUMBER" if sample and ids >= VOTE_SHARE * len(sample) else None


def entity_from_values(values: list[str]) -> str | None:
    """Column vote with the model: the top entity of each sampled value; the column is that entity if enough agree."""
    sample = _sample(values)
    votes = Counter()
    for v in sample:
        # a value votes only if the match is (almost) all of it: "call Ramesh on …" is free text, not a name column
        hits = [h for h in analyzer().analyze(v, language="en", entities=ENTITIES) if _covers(h, v)]
        if hits:
            votes[max(hits, key=lambda h: h.score).entity_type] += 1
    if not votes:
        return None
    entity, count = votes.most_common(1)[0]
    # LOCATION never wins a vote: a "city" or "state" column alone is not personal data; addresses come via the header
    return entity if entity != "LOCATION" and count >= VOTE_SHARE * len(sample) else None


def _covers(hit, text: str) -> bool:
    return hit.end - hit.start >= 0.8 * len(text.strip())


def mask_value(entity: str, value: str) -> str:
    return POLICY[entity](value) if value.strip() else value


def redact_text(text: str) -> tuple[str, Counter]:
    """Free text: find each PII span and mask it in place. Returns the text and a count per entity."""
    hits = [h for h in analyzer().analyze(text, language="en", entities=ENTITIES)
            # a bare place ("Chennai" in a city column) is not personal data; a place inside longer text is
            if not (h.entity_type == "LOCATION" and _covers(h, text))]
    if not hits:
        return text, Counter()
    result = _anonymizer().anonymize(text=text, analyzer_results=hits, operators=_OPERATORS)
    return result.text, Counter(item.entity_type for item in result.items)
