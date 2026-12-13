"""PII detection + masking, shared by every document type.
Detection = Presidio recognizers (regex + checksum + context) and spaCy NER for names/places.
Masking = one policy (mask_value): PII → <TYPE_n> token, Aadhaar → last 4, IFSC/pincode kept."""

import re
from collections import Counter
from functools import cache

from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
from presidio_analyzer.predefined_recognizers import InAadhaarRecognizer, InPanRecognizer
from presidio_anonymizer import AnonymizerEngine, OperatorConfig


def _aadhaar(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    # UIDAI's own "masked Aadhaar" shows the last 4; anything that isn't 12 digits is hidden whole
    return "XXXX-XXXX-" + digits[-4:] if len(digits) == 12 else "X" * len(value)


class Tokens:
    """One per document. Replaces a value with <TYPE_n>: the same value gets the same token, so rows still join.
    `originals` (token → value) is what goes to the vault for rehydration."""

    def __init__(self) -> None:
        self.originals: dict[str, str] = {}
        self._by_value: dict[tuple[str, str], str] = {}
        self._next = Counter()

    def __call__(self, entity: str, value: str) -> str:
        key = (entity, value.strip())
        if key not in self._by_value:
            self._next[entity] += 1
            token = f"<{entity}_{self._next[entity]}>"
            self._by_value[key], self.originals[token] = token, value
        return self._by_value[key]


# counted, not masked: an IFSC names a bank branch and a pincode an area of thousands of people;
# neither identifies a person on its own (DPDP Act s.2(t)), see docs/ASSUMPTIONS.md
KEEP = {"IFSC", "IN_PINCODE"}
AADHAAR_DIGITS = 12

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


def _maybe_aadhaar(value: str) -> bool:
    """An unlabelled 12-digit ID may be an Aadhaar: mask it rather than vault it (a 12-digit bank account loses
    rehydrate, the safe side). "+91 ..." is a phone with its country code."""
    return len(re.sub(r"\D", "", value)) == AADHAAR_DIGITS and not value.strip().startswith("+")


def mask_value(entity: str, value: str, tokens: Tokens) -> str:
    """The one masking policy: every PII value becomes a token (fully hidden, reversible via the vault),
    except Aadhaar, which is masked and never vaulted (D12), and IFSC/pincode, which stay."""
    if not value.strip() or entity in KEEP:
        return value
    if entity == "IN_AADHAAR" or (entity == "ID_NUMBER" and _maybe_aadhaar(value)):
        return _aadhaar(value)
    return tokens(entity, value)


def redact_text(text: str, tokens: Tokens) -> tuple[str, Counter]:
    """Free text: find each PII span and mask it in place. Returns the text and a count per entity."""
    hits = [h for h in analyzer().analyze(text, language="en", entities=ENTITIES)
            # a bare place ("Chennai" in a city column) is not personal data; a place inside longer text is
            if not (h.entity_type == "LOCATION" and _covers(h, text))]
    if not hits:
        return text, Counter()
    operators = {e: OperatorConfig("custom", {"lambda": lambda v, e=e: mask_value(e, v, tokens)}) for e in ENTITIES}
    result = _anonymizer().anonymize(text=text, analyzer_results=hits, operators=operators)
    return result.text, Counter(item.entity_type for item in result.items)
