"""Presidio/spaCy PII recognizer engine, shape filters, and column-level heuristics."""

import re
import threading
from collections import Counter

from presidio_analyzer import (
    AnalyzerEngine,
    BatchAnalyzerEngine,
    EntityRecognizer,
    Pattern,
    PatternRecognizer,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import InAadhaarRecognizer, InPanRecognizer
from presidio_anonymizer import AnonymizerEngine

from app.core.rules import Rules, load
from app.processing.privacy.tokens import Tokens
from app.processing.text_match import any_of

AADHAAR_DIGITS = 12
# Only these are asked of Presidio: its US/UK recognizers otherwise report an Indian mobile as a UK NHS number.
ENTITIES = [
    "PERSON", "LOCATION", "EMAIL_ADDRESS", "IN_AADHAAR",
    "IN_PAN", "PHONE_NUMBER", "IFSC", "ADDRESS", "SURVEY_NUMBER",
]
FIELD_ENTITIES = [e for e in ENTITIES if e != "LOCATION"]
# a header or sheet name is one bare word: NER guesses there ("kyc", "ifsc" as people), shaped IDs are still sure
LABEL_ENTITIES = [e for e in FIELD_ENTITIES if e != "PERSON"]
NUMBER_ENTITIES = {"IN_AADHAAR", "PHONE_NUMBER", "ACCOUNT_NUMBER"}  # header names that may label an ID column
ID_DIGITS = 8  # phone 10, Aadhaar 12, account 9-18; amounts, units and pincodes (6) are shorter
VOTE_SAMPLE = 50  # values checked per column
VOTE_SHARE = 0.5  # share of sampled values that must agree for the whole column to count as PII
MIN_SCORE = 0.4  # Presidio's weakest patterns (a PAN-shaped "16-11-2026" scores 0.05) are guesses, not findings
# Bake-off (eval/ner_bakeoff.py, 48 Indian names + 19 traps + real govt pages): trf 96% found / 2 false alarms
# vs lg 92% / 9, and no false names on real pages; ~150 ms a page on CPU. Another model = this one line.
NER_MODEL = "en_core_web_trf"

# A hit must also have the value's real shape. Found on real government PDFs: "Government" and "generating" as
# PANs (Presidio's context word "pan" matches inside "company"), dates "02.01.2019" and a pincode as phones.
SHAPE = {
    "IN_PAN": re.compile(r"[A-Z]{5}\d{4}[A-Z]", re.IGNORECASE),  # a PAN typed in lowercase is still a PAN
    # a name has no run of 3+ digits (trf called the IFSC "SBIN0001234" a person); one OCR slip ("Ku1karni") is fine
    "PERSON": re.compile(r"(?!.*\d{3})[^\n]+"),
    # Indian numbers: 10-digit mobile, or STD code + landline; never a "/" (deed no. "2345/2025-26" has 10 digits)
    "PHONE_NUMBER": re.compile(r"(?=(?:\D*\d){10})[+\d\s().-]+"),
}

class LabelledRule(Rules):
    """Schema entry defining a context-labelled regex recognizer."""

    entity: str
    label: str
    value: str  # regex
    score: float


class PiiRules(Rules):
    """PII vocabulary and labelled recognizer patterns from ``privacy/rules.yaml``."""

    honorifics: list[str]
    header_hints: dict[str, str]
    person_header_words: list[str]
    not_a_person: list[str]
    org_words: list[str]
    labelled: list[LabelledRule]


def rules() -> PiiRules:
    """Load PII detection vocabulary from ``privacy/rules.yaml``."""
    return load("privacy/rules.yaml", PiiRules)


class LabelledValue(EntityRecognizer):
    """Context recognizer matching values immediately following label keywords."""

    def __init__(self, entity: str, label: str, value: str, score: float):
        """Compile ``label`` + separator + captured ``value`` recognizer pattern."""
        super().__init__(supported_entities=[entity], name=f"labelled_{entity.lower()}")
        self.rx = re.compile(rf"(?:{label})\s*[:.\-]?\s*(?:no\.?|number)?\s*[:.\-]?\s*({value})", re.IGNORECASE)
        self.score = score

    def load(self) -> None:  # nothing to load
        """No-op hook required by Presidio's ``EntityRecognizer`` base class."""

    def analyze(self, text: str, entities: list[str], nlp_artifacts: object = None) -> list[RecognizerResult]:
        """Return spans covering the value portion while keeping labels intact."""
        out = []
        for m in self.rx.finditer(text):
            raw = m.group(1)
            value = raw.lstrip(" :.-,").rstrip(" ,-")  # separators around the value stay readable
            start = m.start(1) + len(raw) - len(raw.lstrip(" :.-,"))
            if value and not value.startswith("<"):  # "<LOCATION_1>" is our own token, already hidden
                out.append(RecognizerResult(self.supported_entities[0], start, start + len(value), self.score))
        return out


_ENGINE_LOCK = threading.RLock()
_ANALYZER: AnalyzerEngine | None = None
_BATCH_ANALYZER: BatchAnalyzerEngine | None = None
_ANONYMIZER: AnonymizerEngine | None = None


def analyzer() -> AnalyzerEngine:
    """Return the lazily initialized process-wide Presidio ``AnalyzerEngine``."""
    global _ANALYZER
    if _ANALYZER is not None:
        return _ANALYZER
    with _ENGINE_LOCK:
        if _ANALYZER is None:
            nlp = NlpEngineProvider(nlp_configuration={
                "nlp_engine_name": "spacy", "models": [{"lang_code": "en", "model_name": NER_MODEL}],
            }).create_engine()
            engine = AnalyzerEngine(nlp_engine=nlp)
            engine.registry.add_recognizer(InAadhaarRecognizer())  # regex + Verhoeff checksum; off by default
            engine.registry.add_recognizer(InPanRecognizer())  # off by default
            engine.registry.add_recognizer(PatternRecognizer(
                supported_entity="IFSC", patterns=[Pattern("ifsc", r"\b[A-Z]{4}0[A-Z0-9]{6}\b", 0.6)],
            ))
            for rule in rules().labelled:
                label = rule.label.replace("{honorifics}", any_of(rules().honorifics))
                engine.registry.add_recognizer(LabelledValue(rule.entity, label, rule.value, rule.score))
            _ANALYZER = engine
    return _ANALYZER


def batch_analyzer() -> BatchAnalyzerEngine:
    """Return the shared Presidio ``BatchAnalyzerEngine`` wrapping :func:`analyzer`."""
    global _BATCH_ANALYZER
    if _BATCH_ANALYZER is not None:
        return _BATCH_ANALYZER
    with _ENGINE_LOCK:
        if _BATCH_ANALYZER is None:
            _BATCH_ANALYZER = BatchAnalyzerEngine(analyzer_engine=analyzer())
    return _BATCH_ANALYZER


def anonymizer() -> AnonymizerEngine:
    """Return the shared Presidio ``AnonymizerEngine``."""
    global _ANONYMIZER
    if _ANONYMIZER is not None:
        return _ANONYMIZER
    with _ENGINE_LOCK:
        if _ANONYMIZER is None:
            _ANONYMIZER = AnonymizerEngine()
    return _ANONYMIZER


def warmup() -> None:
    """Preload NLP models and Presidio engines so readiness reflects warm workers."""
    analyzer()
    batch_analyzer()
    anonymizer()


def entity_from_header(header: str) -> str | None:
    """Infer an entity type from a spreadsheet or JSON column name."""
    r = rules()
    words = set(re.split(r"[^a-z]+", header.lower()))
    if words & set(r.person_header_words):
        return None if words & set(r.not_a_person) else "PERSON"
    return next((r.header_hints[w] for w in words if w in r.header_hints), None)


def _sample(values: list[str]) -> list[str]:
    return [v for v in values if v.strip()][:VOTE_SAMPLE]


def entity_from_numbers(values: list[str]) -> str | None:
    """Detect numeric ID columns using digit length without invoking NLP."""
    sample = _sample(values)
    ids = sum(1 for v in sample if (d := re.sub(r"[\s+-]", "", v)).isdigit() and len(d) >= ID_DIGITS)
    return "ID_NUMBER" if sample and ids >= VOTE_SHARE * len(sample) else None


def entity_from_values(values: list[str]) -> str | None:
    """Infer a column's PII entity type by majority vote over sampled cell values."""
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


def has_shape(hit: RecognizerResult, text: str) -> bool:
    """Verify a Presidio match satisfies structural shape constraints for its entity type."""
    return hit.entity_type not in SHAPE or bool(SHAPE[hit.entity_type].fullmatch(text[hit.start:hit.end].strip()))


def filter_hits(hits: list[RecognizerResult], text: str, tokens: Tokens) -> list[RecognizerResult]:
    """Filter out full-span locations, organization names, malformed shapes, and keep-listed names."""
    # Cut at the line break first: a name NER runs into "Board Office" on the next line must not be dropped as an org.
    return [
        h for h in (_one_line(h, text) for h in hits)
        # a bare place ("Chennai" in a city column) is not personal data; a place inside longer text is
        if not (h.entity_type == "LOCATION" and _covers(h, text))
        and not _is_org_name(h, text)
        and has_shape(h, text) and text[h.start:h.end].strip() not in tokens.keep
    ]


def _covers(hit: RecognizerResult, text: str) -> bool:
    return hit.end - hit.start >= 0.8 * len(text.strip())


def _one_line(hit: RecognizerResult, text: str) -> RecognizerResult:
    if (cut := text.find("\n", hit.start, hit.end)) != -1:
        hit.end = cut
    return hit


def _is_org_name(hit: RecognizerResult, text: str) -> bool:
    words = set(re.findall(r"[a-z]+", text[hit.start:hit.end].lower()))
    return hit.entity_type == "PERSON" and bool(words & set(rules().org_words))
