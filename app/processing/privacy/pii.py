"""Shared PII detection, tokenization, and redaction policy enforcement."""

import re
import threading
from collections import Counter
from typing import Literal

from presidio_analyzer import (
    AnalyzerEngine,
    BatchAnalyzerEngine,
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
from pydantic import Field

from app.core.rules import Rules, load
from app.domain.document import SensitivityLevel
from app.processing.text_match import any_of, map_strings

REMOVED = "[REMOVED]"
Strategy = Literal["token", "mask", "remove", "keep"]
TOKEN_RE = re.compile(r"<([A-Z_]+)_\d+>")


def token_type(token: str) -> str:
    """Extract entity name from a token such as '<PERSON_1>'."""
    m = TOKEN_RE.fullmatch(token)
    if not m:
        raise ValueError(f"invalid token: {token!r}")
    return m.group(1)


class LabelledRule(Rules):
    """Schema entry defining a context-labelled regex recognizer."""

    entity: str
    label: str
    value: str
    score: float


class PiiRules(Rules):
    """PII vocabulary and labelled recognizer patterns from ``privacy/rules.yaml``."""

    honorifics: list[str]
    header_hints: dict[str, str]
    person_header_words: list[str]
    not_a_person: list[str]
    labelled: list[LabelledRule]


def rules() -> PiiRules:
    """Load PII detection vocabulary from ``privacy/rules.yaml``."""
    return load("privacy/rules.yaml", PiiRules)


class RedactionPolicy(Rules):
    """Per-entity and per-sensitivity redaction actions from ``privacy/redaction.yaml``."""

    default: Strategy
    by_entity: dict[str, Strategy]
    by_level: dict[SensitivityLevel, dict[str, Strategy]] = Field(default_factory=dict)


def redaction() -> RedactionPolicy:
    """Load redaction strategies from ``privacy/redaction.yaml``."""
    return load("privacy/redaction.yaml", RedactionPolicy)


def strategy(entity: str, level: SensitivityLevel | None = None) -> Strategy:
    """Resolve the configured redaction strategy for ``entity`` and optional ``level``."""
    policy = redaction()
    return policy.by_level.get(level, {}).get(entity) or policy.by_entity.get(entity) or policy.default


def _mask(value: str) -> str:
    return re.sub(r"[A-Za-z0-9]", "X", value)


class Tokens:
    """Per-document deterministic pseudonymizer tracking originals and visual redactions."""

    def __init__(self) -> None:
        """Initialize token tables and detected entity sets for a single document."""
        self.originals: dict[str, str] = {}
        self.hidden: dict[str, str] = {}
        self._by_value: dict[tuple[str, str], str] = {}
        self._next = Counter()
        self.found: set[str] = set()
        self.keep: set[str] = set()

    def tokenize(self, entity: str, value: str) -> str:
        """Assign or reuse a deterministic per-document token like ``<PERSON_1>``."""
        if (typed := self.hidden.get(value.strip(), "")).startswith("<"):
            return typed
        key = (entity, value.strip())
        self.found.add(entity)
        if key not in self._by_value:
            self._next[entity] += 1
            token = f"<{entity}_{self._next[entity]}>"
            self._by_value[key], self.originals[token] = token, value
        self.hidden[value.strip()] = self._by_value[key]
        return self._by_value[key]

    def __call__(self, entity: str, value: str) -> str:
        """Alias for :meth:`tokenize`."""
        return self.tokenize(entity, value)

    def hide(self, entity: str, value: str, shown: str) -> None:
        """Record an irreversible redaction (masked or removed) without placing it in the vault."""
        self.hidden[value.strip()] = shown.strip()
        self.found.add(entity)


AADHAAR_DIGITS = 12

# Only these are asked of Presidio: its US/UK recognizers otherwise report an Indian mobile as a UK NHS number.
ENTITIES = ["PERSON", "LOCATION", "EMAIL_ADDRESS", "IN_AADHAAR", "IN_PAN", "PHONE_NUMBER", "IFSC", "ADDRESS",
            "SURVEY_NUMBER"]

FIELD_ENTITIES = [e for e in ENTITIES if e != "LOCATION"]
# a header or sheet name is one bare word: NER guesses there ("kyc", "ifsc" as people), shaped IDs are still sure
LABEL_ENTITIES = [e for e in FIELD_ENTITIES if e != "PERSON"]

NUMBER_ENTITIES = {"IN_AADHAAR", "PHONE_NUMBER", "ACCOUNT_NUMBER"}  # header names that may label an ID column
ID_DIGITS = 8  # phone 10, Aadhaar 12, account 9-18; amounts, units and pincodes (6) are shorter
VOTE_SAMPLE = 50  # values checked per column
VOTE_SHARE = 0.5  # share of sampled values that must agree for the whole column to count as PII


class LabelledValue(EntityRecognizer):
    """Context recognizer matching values immediately following label keywords."""

    def __init__(self, entity: str, label: str, value: str, score: float):
        """Compile ``label`` + separator + captured ``value`` recognizer pattern."""
        super().__init__(supported_entities=[entity], name=f"labelled_{entity.lower()}")
        self.rx = re.compile(rf"(?:{label})\s*[:.\-]?\s*(?:no\.?|number)?\s*[:.\-]?\s*({value})", re.IGNORECASE)
        self.score = score

    def load(self) -> None:
        """No-op hook required by Presidio's ``EntityRecognizer`` base class."""
        pass

    def analyze(self, text: str, entities: list[str], nlp_artifacts: object = None) -> list[RecognizerResult]:
        """Return spans covering the value portion while keeping labels intact."""
        out = []
        for m in self.rx.finditer(text):
            raw = m.group(1)
            value = raw.lstrip(" :.-,").rstrip(" ,-")  # Keep surrounding delimiters unredacted.
            start = m.start(1) + len(raw) - len(raw.lstrip(" :.-,"))
            if value and not value.startswith("<"):  # Skip already-inserted tokens.
                out.append(RecognizerResult(self.supported_entities[0], start, start + len(value), self.score))
        return out


# Bake-off (eval/ner_bakeoff.py, 48 Indian names + 19 traps + real govt pages): trf 96% found / 2 false alarms
# vs lg 92% / 9, and no false names on real pages; ~150 ms a page on CPU. Another model = this one line.
NER_MODEL = "en_core_web_trf"


_ENGINE_LOCK = threading.RLock()
_ANALYZER: AnalyzerEngine | None = None
_BATCH_ANALYZER: BatchAnalyzerEngine | None = None
_ANONYMIZER: AnonymizerEngine | None = None


def analyzer() -> AnalyzerEngine:
    """Built once per process under a lock: loading spaCy takes seconds and a few hundred MB."""
    global _ANALYZER
    if _ANALYZER is not None:
        return _ANALYZER
    with _ENGINE_LOCK:
        if _ANALYZER is None:
            nlp = NlpEngineProvider(nlp_configuration={
                "nlp_engine_name": "spacy", "models": [{"lang_code": "en", "model_name": NER_MODEL}]}).create_engine()
            engine = AnalyzerEngine(nlp_engine=nlp)
            engine.registry.add_recognizer(InAadhaarRecognizer())  # regex + Verhoeff checksum; off by default
            engine.registry.add_recognizer(InPanRecognizer())  # off by default
            engine.registry.add_recognizer(PatternRecognizer(
                supported_entity="IFSC", patterns=[Pattern("ifsc", r"\b[A-Z]{4}0[A-Z0-9]{6}\b", 0.6)]))
            for rule in rules().labelled:
                label = rule.label.replace("{honorifics}", any_of(rules().honorifics))
                engine.registry.add_recognizer(LabelledValue(rule.entity, label, rule.value, rule.score))
            _ANALYZER = engine
    return _ANALYZER


def _batch_analyzer() -> BatchAnalyzerEngine:
    global _BATCH_ANALYZER
    if _BATCH_ANALYZER is not None:
        return _BATCH_ANALYZER
    with _ENGINE_LOCK:
        if _BATCH_ANALYZER is None:
            _BATCH_ANALYZER = BatchAnalyzerEngine(analyzer_engine=analyzer())
    return _BATCH_ANALYZER


def warmup() -> None:
    """Preload the NLP engine and anonymizer at startup so /ready reflects real readiness."""
    analyzer()
    _batch_analyzer()
    _anonymizer()


def _anonymizer() -> AnonymizerEngine:
    global _ANONYMIZER
    if _ANONYMIZER is not None:
        return _ANONYMIZER
    with _ENGINE_LOCK:
        if _ANONYMIZER is None:
            _ANONYMIZER = AnonymizerEngine()
    return _ANONYMIZER


def entity_from_header(header: str) -> str | None:
    """Infer an entity type from a spreadsheet/JSON column or key name."""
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
        hits = [h for h in analyzer().analyze(v, language="en", entities=ENTITIES) if _covers(h, v) and has_shape(h, v)]
        if hits:
            votes[max(hits, key=lambda h: h.score).entity_type] += 1
    if not votes:
        return None
    entity, count = votes.most_common(1)[0]
    return entity if entity != "LOCATION" and count >= VOTE_SHARE * len(sample) else None


def _covers(hit: RecognizerResult, text: str) -> bool:
    return hit.end - hit.start >= 0.8 * len(text.strip())


def _maybe_aadhaar(value: str) -> bool:
    return len(re.sub(r"\D", "", value)) == AADHAAR_DIGITS and not value.strip().startswith("+")


def mask_value(entity: str, value: str, tokens: Tokens) -> str:
    """Apply the configured strategy (token, mask, remove, keep) to ``value``."""
    if entity == "ID_NUMBER" and _maybe_aadhaar(value):
        entity = "IN_AADHAAR"
    how = strategy(entity)
    if not value.strip() or how == "keep":
        return value
    if how == "token":
        return tokens(entity, value)
    shown = _mask(value) if how == "mask" else REMOVED
    tokens.hide(entity, value, shown)
    return shown


def apply_level(result: dict, tokens: Tokens, level: SensitivityLevel) -> dict:
    """Apply sensitivity-tier overrides and drop overwritten entries from ``tokens.originals``."""
    swaps = {}
    for token, value in list(tokens.originals.items()):
        how = strategy(token_type(token), level)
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
    return map_strings(result, lambda s: TOKEN_RE.sub(lambda m: swaps.get(m[0], m[0]), s), keys=True)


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


def has_shape(hit: RecognizerResult, text: str) -> bool:
    """Verify a Presidio match satisfies structural shape constraints for its entity type."""
    return hit.entity_type not in SHAPE or bool(SHAPE[hit.entity_type].fullmatch(text[hit.start:hit.end].strip()))


def _one_line(hit: RecognizerResult, text: str) -> RecognizerResult:
    if (cut := text.find("\n", hit.start, hit.end)) != -1:
        hit.end = cut
    return hit


_ORG_WORDS = {
    "ministry", "department", "government", "authority", "commission", "board",
    "corporation", "directorate", "company", "limited", "ltd", "court", "tribunal",
    "council", "university", "bank", "secretariat",
}


def _is_org_name(hit: RecognizerResult, text: str) -> bool:
    return hit.entity_type == "PERSON" and bool(set(re.findall(r"[a-z]+", text[hit.start:hit.end].lower())) & _ORG_WORDS)


def _filter_hits(hits: list[RecognizerResult], text: str, tokens: Tokens) -> list[RecognizerResult]:
    return [
        _one_line(h, text) for h in hits
        if not (h.entity_type == "LOCATION" and _covers(h, text))
        and not _is_org_name(h, text)
        and has_shape(h, text) and text[h.start:h.end].strip() not in tokens.keep
    ]


def _anonymize_hits(text: str, hits: list[RecognizerResult], tokens: Tokens) -> tuple[str, Counter]:
    if not hits:
        return text, Counter()
    operators = {e: OperatorConfig("custom", {"lambda": lambda v, e=e: mask_value(e, v, tokens)}) for e in ENTITIES}
    result = _anonymizer().anonymize(text=text, analyzer_results=hits, operators=operators)
    return result.text, Counter(item.entity_type for item in result.items)


def redact_text(text: str, tokens: Tokens, entities: list[str] = ENTITIES) -> tuple[str, Counter]:
    """Detect and mask PII spans in free text, returning redacted text and entity counts."""
    raw_hits = analyzer().analyze(text, language="en", entities=entities, score_threshold=MIN_SCORE)
    return _anonymize_hits(text, _filter_hits(raw_hits, text, tokens), tokens)


def redact_texts(texts: list[str], tokens: Tokens, entities: list[str] = ENTITIES,
                 batch_size: int = 64) -> tuple[list[str], Counter]:
    """Batch-redact multiple text strings via ``BatchAnalyzerEngine``."""
    non_empty_idx = [i for i, t in enumerate(texts) if t.strip()]
    if not non_empty_idx:
        return list(texts), Counter()
    inputs = [texts[i] for i in non_empty_idx]
    batch_hits = list(_batch_analyzer().analyze_iterator(
        inputs, language="en", batch_size=batch_size, entities=entities, score_threshold=MIN_SCORE,
    ))
    out = list(texts)
    total: Counter = Counter()
    for idx, text, raw_hits in zip(non_empty_idx, inputs, batch_hits):
        cleaned, counts = _anonymize_hits(text, _filter_hits(raw_hits, text, tokens), tokens)
        out[idx] = cleaned
        total += counts
    return out, total


def redact_pages(pages: list[str], tokens: Tokens) -> tuple[list[str], Counter]:
    """Redact full page texts in two passes so tokens found on later pages are applied everywhere."""
    counts = Counter()
    out = []
    for page in pages:
        # Replace known tokens first so field-level entities retain their assigned tokens.
        text, c = redact_text(replace_known(page, tokens), tokens)
        out.append(text)
        counts += c
    return [replace_known(page, tokens) for page in out], counts


def redact_strings[T](value: T, tokens: Tokens, counts: Counter, entities: list[str] = FIELD_ENTITIES) -> T:
    """Recursively redact extracted string values while preserving standalone location labels."""
    def _redact_one(text: str) -> str:
        if tokens.hidden.get(text.strip(), "").startswith("<LOCATION_"):
            return text
        cleaned, c = redact_text(replace_known(text, tokens, skip="<LOCATION_"), tokens, entities)
        counts.update(c)
        return cleaned

    return map_strings(value, _redact_one)


def replace_known(text: str, tokens: Tokens, skip: str | None = None) -> str:
    """Replace already-seen PII substrings in ``text`` longest-first across line breaks."""
    # longest first: "Ramesh Kumar" before "Ramesh"
    for value, shown in sorted(tokens.hidden.items(), key=lambda kv: -len(kv[0])):
        if skip and shown.startswith(skip):
            continue
        # whole words only: a stray "Round" hit must not turn "Roundabout" into "<PERSON_3>about"
        # any whitespace between words: a value read from one line may wrap onto two in the page text
        if not value.split():
            continue  # an empty pattern would match between every character
        pattern = r"\s+".join(map(re.escape, value.split()))
        text = re.sub(rf"(?<!\w){pattern}(?!\w)", lambda _, shown=shown: shown, text)
    return text
