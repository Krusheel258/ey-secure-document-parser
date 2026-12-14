"""PII detection + masking, shared by every document type.
Detection = Presidio recognizers (regex + checksum + context) and spaCy NER for names/places.
Masking = one policy (mask_value), from redaction.yaml: per entity type token / mask / remove / keep,
then stricter per sensitivity level (apply_level).
Context rules (LabelledValue) add Aadhaar-by-label, ADDRESS, honorific names and survey numbers."""

import json
import re
from collections import Counter
from functools import cache
from pathlib import Path

import yaml
from presidio_analyzer import (
    AnalyzerEngine,
    EntityRecognizer,
    Pattern,
    PatternRecognizer,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import (
    InAadhaarRecognizer,
    InPanRecognizer,
)
from presidio_anonymizer import AnonymizerEngine, OperatorConfig

REDACTION = yaml.safe_load((Path(__file__).parent / "redaction.yaml").read_text())
REMOVED = "[REMOVED]"


def strategy(entity: str, level: str | None = None) -> str:
    by_level = (REDACTION.get("by_level") or {}).get(level) or {}
    return by_level.get(entity) or REDACTION["by_entity"].get(entity) or REDACTION["default"]


def _mask(value: str) -> str:
    # every letter and digit hidden (Aadhaar: no last 4, D26); the shape stays so a reader sees "an ID was here"
    return re.sub(r"[A-Za-z0-9]", "X", value)


class Tokens:
    """One per document. Replaces a value with <TYPE_n>: the same value gets the same token, so rows still join.
    `originals` (token → value) is what goes to the vault for rehydration.
    `hidden` (value as found → what replaced it) also covers Aadhaar masks, which are never vaulted:
    it tells the document-redaction stage what to black out on the page."""

    def __init__(self) -> None:
        self.originals: dict[str, str] = {}
        self.hidden: dict[str, str] = {}
        self._by_value: dict[tuple[str, str], str] = {}
        self._next = Counter()
        self.found: set[str] = set()  # entity types seen in this document (drives its sensitivity)
        self.keep: set[str] = set()   # known non-personal names in this document (the matched board's own names)

    def __call__(self, entity: str, value: str) -> str:
        if (typed := self.hidden.get(value.strip(), "")).startswith("<"):
            return typed  # first typing wins: a label already said what this is; NER's later guess doesn't re-type it
        key = (entity, value.strip())
        self.found.add(entity)
        if key not in self._by_value:
            self._next[entity] += 1
            token = f"<{entity}_{self._next[entity]}>"
            self._by_value[key], self.originals[token] = token, value
        self.hidden[value.strip()] = self._by_value[key]
        return self._by_value[key]


AADHAAR_DIGITS = 12

# Only these are asked of Presidio: its US/UK recognizers otherwise report an Indian mobile as a UK NHS number.
ENTITIES = ["PERSON", "LOCATION", "EMAIL_ADDRESS", "IN_AADHAAR", "IN_PAN", "PHONE_NUMBER", "IFSC", "ADDRESS",
            "SURVEY_NUMBER"]

FIELD_ENTITIES = [e for e in ENTITIES if e != "LOCATION"]
# a header or sheet name is one bare word: NER guesses there ("kyc", "ifsc" as people), shaped IDs are still sure
LABEL_ENTITIES = [e for e in FIELD_ENTITIES if e != "PERSON"]

# Column header words → entity. Used after the data: to name an ID column, or when the data found nothing.
HEADER_HINTS = {
    "aadhaar": "IN_AADHAAR", "aadhar": "IN_AADHAAR", "uid": "IN_AADHAAR",
    "pan": "IN_PAN",
    "phone": "PHONE_NUMBER", "mobile": "PHONE_NUMBER", "contact": "PHONE_NUMBER",
    "email": "EMAIL_ADDRESS", "mail": "EMAIL_ADDRESS",
    "address": "ADDRESS", "addr": "ADDRESS",  # a home address: personal (a bare city is LOCATION)
    "account": "ACCOUNT_NUMBER", "acct": "ACCOUNT_NUMBER", "consumer": "ACCOUNT_NUMBER",
    "ifsc": "IFSC",
    "pincode": "IN_PINCODE", "pin": "IN_PINCODE", "postal": "IN_PINCODE", "zip": "IN_PINCODE",
}
NOT_A_PERSON = {"bank", "branch", "company", "product", "file", "scheme", "board"}

NUMBER_ENTITIES = {"IN_AADHAAR", "PHONE_NUMBER", "ACCOUNT_NUMBER"}  # header names that may label an ID column
ID_DIGITS = 8  # phone 10, Aadhaar 12, account 9-18; amounts, units and pincodes (6) are shorter
VOTE_SAMPLE = 50  # values checked per column
VOTE_SHARE = 0.5  # share of sampled values that must agree for the whole column to count as PII


class LabelledValue(EntityRecognizer):
    """Context rule: a value right after its label ("Aadhaar No. 2345 …", "residing at …", "Thiru Ramesh").
    Only the value is reported, so the label word stays readable. Catches what patterns and NER miss:
    invalid-checksum Aadhaars (the brief's own fake data), street addresses, names after Indian honorifics."""

    def __init__(self, entity: str, label: str, value: str, score: float):
        super().__init__(supported_entities=[entity], name=f"labelled_{entity.lower()}")
        self.rx = re.compile(rf"(?:{label})\s*[:.\-]?\s*(?:no\.?|number)?\s*[:.\-]?\s*({value})", re.IGNORECASE)
        self.score = score

    def load(self) -> None:  # nothing to load
        pass

    def analyze(self, text, entities, nlp_artifacts=None):
        out = []
        for m in self.rx.finditer(text):
            raw = m.group(1)
            value = raw.lstrip(" :.-,").rstrip(" ,-")  # separators around the value stay readable
            start = m.start(1) + len(raw) - len(raw.lstrip(" :.-,"))
            if value and not value.startswith("<"):  # "<LOCATION_1>" is our own token, already hidden
                out.append(RecognizerResult(self.supported_entities[0], start, start + len(value), self.score))
        return out


# label regex, value regex, score: higher than Presidio's guesses so the labelled reading wins an overlap
LABELLED = [
    ("IN_AADHAAR", r"\b(?:aadhaa?r|uid)\b", r"\d{4}[\s-]{0,20}\d{4}[\s-]{0,20}\d{4}\b", 0.95),  # whatever its checksum
    # \b after the label: not "addressed to", "addressee"
    ("ADDRESS", r"\b(?:residing at|resident of|r/o|address)\b", r"(?!\d{6}\b)[^\n;]{3,120}?(?=,?\s*-?\s*\b\d{6}\b|\n|;|$|,?\s*hereinafter)", 0.85),
     # (?!pincode): once a token is stripped, "residing at - 560003, who…" must not read as a new address
    ("PERSON", r"\b(?:thiru|tmt|selvi|sri|smt|shri|kumari|s/o|d/o|w/o|c/o)\.?",
     r"(?-i:[A-Z][a-zA-Z.]*(?:\s+[A-Z][a-zA-Z.]*){0,3})", 0.85),
    # not "S. No.": in tables that is a serial number
    ("SURVEY_NUMBER", r"\b(?:survey|sy)\b", r"\d+(?:[/-]\d+[A-Z]?)*\b", 0.85),
]


# Bake-off (eval/ner_bakeoff.py, 48 Indian names + 19 traps + real govt pages): trf 96% found / 2 false alarms
# vs lg 92% / 9, and no false names on real pages; ~150 ms a page on CPU. Another model = this one line.
NER_MODEL = "en_core_web_trf"


@cache
def analyzer() -> AnalyzerEngine:
    """Built once per process: loading the spaCy model takes seconds and a few hundred MB."""
    nlp = NlpEngineProvider(nlp_configuration={
        "nlp_engine_name": "spacy", "models": [{"lang_code": "en", "model_name": NER_MODEL}]}).create_engine()
    engine = AnalyzerEngine(nlp_engine=nlp)
    engine.registry.add_recognizer(InAadhaarRecognizer())  # regex + Verhoeff checksum; off by default
    engine.registry.add_recognizer(InPanRecognizer())  # off by default
    engine.registry.add_recognizer(PatternRecognizer(
        supported_entity="IFSC", patterns=[Pattern("ifsc", r"\b[A-Z]{4}0[A-Z0-9]{6}\b", 0.6)]))
    for entity, label, value, score in LABELLED:
        engine.registry.add_recognizer(LabelledValue(entity, label, value, score))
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
        hits = [h for h in analyzer().analyze(v, language="en", entities=ENTITIES) if _covers(h, v) and has_shape(h, v)]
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
    """The one masking policy, per entity type from redaction.yaml. An unlabelled 12-digit ID may be an
    Aadhaar, so it gets Aadhaar's strategy."""
    if entity == "ID_NUMBER" and _maybe_aadhaar(value):
        entity = "IN_AADHAAR"
    how = strategy(entity)
    if not value.strip() or how == "keep":
        return value
    if how == "token":
        return tokens(entity, value)
    shown = _mask(value) if how == "mask" else REMOVED
    tokens.hidden[value.strip()] = shown.strip()
    tokens.found.add(entity)
    return shown


def apply_level(result: dict, tokens: Tokens, level: str) -> dict:
    """The level's stricter rules, once the level is known: a token whose type the level masks, removes or keeps
    is swapped everywhere in the result, and its original leaves the vault list (nothing left to rehydrate)."""
    swaps = {}
    for token, value in list(tokens.originals.items()):
        how = strategy(token[1:].rsplit("_", 1)[0], level)
        if how != "token":
            swaps[token] = {"mask": _mask(value), "remove": REMOVED, "keep": value}[how]
            del tokens.originals[token]
    if not swaps:
        return result
    for value, shown in list(tokens.hidden.items()):
        if shown in swaps:
            if swaps[shown] == value:
                del tokens.hidden[value]  # kept: nothing to black out in the file
            else:
                tokens.hidden[value] = swaps[shown]
    text = json.dumps(result)
    for token, shown in swaps.items():
        text = text.replace(token, json.dumps(shown)[1:-1])  # tokens end in ">": <X_1> can't match inside <X_10>
    return json.loads(text)


MIN_SCORE = 0.4  # Presidio's weakest patterns (a PAN-shaped "16-11-2026" scores 0.05) are guesses, not findings

# A hit must also have the value's real shape. Found on real government PDFs: "Government" and "generating" as
# PANs (Presidio's context word "pan" matches inside "company"), dates "02.01.2019" and a pincode as phones.
SHAPE = {
    "IN_PAN": re.compile(r"[A-Z]{5}\d{4}[A-Z]", re.IGNORECASE),  # a PAN typed in lowercase is still a PAN
    # Indian numbers: 10-digit mobile, or STD code + landline; never a "/" (deed no. "2345/2025-26" has 10 digits)
    # a name has no run of 3+ digits (trf called the IFSC "SBIN0001234" a person); one OCR slip ("Ku1karni") is fine
    "PERSON": re.compile(r"(?!.*\d{3})[^\n]+"),
    "PHONE_NUMBER": re.compile(r"(?=(?:\D*\d){10})[+\d\s().-]+"),
}


def has_shape(hit, text: str) -> bool:
    return hit.entity_type not in SHAPE or bool(SHAPE[hit.entity_type].fullmatch(text[hit.start:hit.end].strip()))


def _one_line(hit, text: str):
    """NER sometimes runs a name on into the next line's label ("Priya Sharma\nAddress"): stop at the line break."""
    if (cut := text.find("\n", hit.start, hit.end)) != -1:
        hit.end = cut
    return hit


def redact_text(text: str, tokens: Tokens, entities: list[str] = ENTITIES) -> tuple[str, Counter]:
    """Free text: find each PII span and mask it in place. Returns the text and a count per entity."""
    hits = [_one_line(h, text) for h in analyzer().analyze(text, language="en", entities=entities,
                                                         score_threshold=MIN_SCORE)
            # a bare place ("Chennai" in a city column) is not personal data; a place inside longer text is
            if not (h.entity_type == "LOCATION" and _covers(h, text))
            and has_shape(h, text) and text[h.start:h.end].strip() not in tokens.keep]
    if not hits:
        return text, Counter()
    operators = {e: OperatorConfig("custom", {"lambda": lambda v, e=e: mask_value(e, v, tokens)}) for e in ENTITIES}
    result = _anonymizer().anonymize(text=text, analyzer_results=hits, operators=operators)
    return result.text, Counter(item.entity_type for item in result.items)


def redact_pages(pages: list[str], tokens: Tokens) -> tuple[list[str], Counter]:
    """Every page's full text, not only the extracted fields: this is the text an LLM may later see.
    Values hidden earlier (e.g. a consumer number found by a bill label, which NER can't know) are
    replaced first, then NER and the pattern rules catch the rest."""
    counts = Counter()
    out = []
    for page in pages:
        # known values first, so they keep their field's token (NER would call an account number a phone)
        text, c = redact_text(replace_known(page, tokens), tokens)
        out.append(text)
        counts += c
    # again: a name NER found only on page 2 must not stay readable on page 1
    return [replace_known(page, tokens) for page in out], counts


def redact_strings(value, tokens: Tokens, counts: Counter, entities: list[str] = FIELD_ENTITIES):
    """Every string inside fields/headers cut from the raw text: values already hidden, then NER + rules.
    Extractors pick fields by layout, not by PII, so a notice's authority line can hold a name and a phone."""
    if isinstance(value, str):
        if tokens.hidden.get(value.strip(), "").startswith("<LOCATION_"):
            # shortcut: a name NER mistyped as a place elsewhere would stay readable as a whole field; NER on one
            # bare word can't settle it ("Tambaram" reads as a person); record who typed a value if this shows up
            return value  # a bare place ("Tambaram" office) stays, as in a city column
        # places stay readable in fields (sensitivity.yaml: not personal; a home address is ADDRESS): the
        # "Tambaram" registrar office, and NER's false places like "Guntas" (a land unit) don't spread into fields
        text, c = redact_text(replace_known(value, tokens, skip="<LOCATION_"), tokens, entities)
        counts.update(c)
        return text
    if isinstance(value, dict):
        return {k: redact_strings(v, tokens, counts, entities) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_strings(v, tokens, counts, entities) for v in value]
    return value


def replace_known(text: str, tokens: Tokens, skip: str | None = None) -> str:
    for value, shown in sorted(tokens.hidden.items(), key=lambda kv: -len(kv[0])):  # longest first: "Ramesh Kumar" before "Ramesh"
        if skip and shown.startswith(skip):
            continue
        # whole words only: a stray "Round" hit must not turn "Roundabout" into "<PERSON_3>about"
        # any whitespace between words: a value read from one line may wrap onto two in the page text
        if not value.split():
            continue  # an empty pattern would match between every character
        pattern = r"\s+".join(map(re.escape, value.split()))
        text = re.sub(rf"(?<!\w){pattern}(?!\w)", lambda _, shown=shown: shown, text)
    return text
