"""Configurable text redaction policy and multi-pass PII masking helpers."""

import re
from collections import Counter
from typing import Literal

from presidio_analyzer import RecognizerResult
from presidio_anonymizer import OperatorConfig
from pydantic import Field

from app.core.rules import Rules, load
from app.domain.document import SensitivityLevel
from app.processing.privacy.engine import (
    AADHAAR_DIGITS,
    ENTITIES,
    FIELD_ENTITIES,
    MIN_SCORE,
    analyzer,
    anonymizer,
    batch_analyzer,
    filter_hits,
)
from app.processing.privacy.tokens import REMOVED, TOKEN_RE, Tokens, token_type
from app.processing.text_match import map_strings

Strategy = Literal["token", "mask", "remove", "keep"]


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


def mask_value(entity: str, value: str, tokens: Tokens) -> str:
    """Apply the configured strategy (token, mask, remove, keep) to ``value``."""
    if entity == "ID_NUMBER" and _maybe_aadhaar(value):
        entity = "IN_AADHAAR"
    how = strategy(entity)
    if not value.strip() or how == "keep":
        return value  # a bare place ("Tambaram" office) stays, as in a city column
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


def redact_text(text: str, tokens: Tokens, entities: list[str] = ENTITIES) -> tuple[str, Counter]:
    """Detect and mask PII spans in free text, returning redacted text and entity counts."""
    raw_hits = analyzer().analyze(text, language="en", entities=entities, score_threshold=MIN_SCORE)
    return _anonymize_hits(text, filter_hits(raw_hits, text, tokens), tokens)


def redact_texts(texts: list[str], tokens: Tokens, entities: list[str] = ENTITIES,
                 batch_size: int = 64) -> tuple[list[str], Counter]:
    """Batch-redact multiple text strings via ``BatchAnalyzerEngine``."""
    non_empty_idx = [i for i, t in enumerate(texts) if t.strip()]
    if not non_empty_idx:
        return list(texts), Counter()
    inputs = [texts[i] for i in non_empty_idx]
    batch_hits = list(batch_analyzer().analyze_iterator(
        inputs, language="en", batch_size=batch_size, entities=entities, score_threshold=MIN_SCORE,
    ))
    out = list(texts)
    total: Counter = Counter()
    for idx, text, raw_hits in zip(non_empty_idx, inputs, batch_hits):
        cleaned, counts = _anonymize_hits(text, filter_hits(raw_hits, text, tokens), tokens)
        out[idx] = cleaned
        total += counts
    return out, total


def redact_pages(pages: list[str], tokens: Tokens) -> tuple[list[str], Counter]:
    """Redact full page texts in two passes so tokens found on later pages apply everywhere."""
    counts = Counter()
    out = []
    for page in pages:
        # Replace known tokens first so field-level entities retain their assigned tokens.
        # known values first, so they keep their field's token (NER would call an account number a phone)
        text, c = redact_text(replace_known(page, tokens), tokens)
        out.append(text)
        counts += c
    # again: a name NER found only on page 2 must not stay readable on page 1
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
            continue
        pattern = r"\s+".join(map(re.escape, value.split()))
        text = re.sub(rf"(?<!\w){pattern}(?!\w)", lambda _, shown=shown: shown, text)
    return text


def _mask(value: str) -> str:
    # every letter and digit hidden (Aadhaar: not even the last 4); the shape stays so a reader sees "an ID was here"
    return re.sub(r"[A-Za-z0-9]", "X", value)


def _maybe_aadhaar(value: str) -> bool:
    return len(re.sub(r"\D", "", value)) == AADHAAR_DIGITS and not value.strip().startswith("+")


def _anonymize_hits(text: str, hits: list[RecognizerResult], tokens: Tokens) -> tuple[str, Counter]:
    if not hits:
        return text, Counter()
    operators = {e: OperatorConfig("custom", {"lambda": lambda v, e=e: mask_value(e, v, tokens)}) for e in ENTITIES}
    result = anonymizer().anonymize(text=text, analyzer_results=hits, operators=operators)
    return result.text, Counter(item.entity_type for item in result.items)
