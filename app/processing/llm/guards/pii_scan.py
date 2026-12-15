"""PII scan of every outgoing prompt and every reply: a finding blocks the call."""

import re

from app.processing.privacy import pii, sensitivity

# our own safe output: tokens (<PERSON_1>) and masked Aadhaar; NER would read "Aadhaar XXXX" as a name
SAFE = re.compile(rf"{pii.TOKEN_RE.pattern}|\bX{{4}}[ -]?X{{4}}[ -]?X{{4}}\b")
CHECKED = [e for e in pii.ENTITIES if pii.strategy(e) != "keep"]  # kept types (IFSC, pincode) stay on purpose


def raw_checked_entities() -> list[str]:
    """Return PII entity types checked even on ``PUBLIC`` raw-text calls."""
    not_personal = set(sensitivity.rules().not_personal)
    return [e for e in CHECKED if e not in not_personal]


def _is_leak(entity: str, value: str) -> bool:
    """Tell real data from a title left beside a token ("Sri <>"), or a date or pincode read as a phone or name.

    Looser than the redactor's own filters on purpose: a name glued to a number or cut by a line break still blocks.
    """
    if entity == "PERSON":
        titles = {t.lower() for t in pii.rules().honorifics}
        return any(len(w) > 1 and w.lower() not in titles for w in re.findall(r"[^\W\d_]+", value))
    return entity != "PHONE_NUMBER" or pii.SHAPE[entity].fullmatch(value.strip()) is not None


def findings(prompt: str, entities: list[str] | None = None) -> list[str]:
    """Return sorted entity types detected in ``prompt``, failing closed on scanner errors."""
    # Replace safe tokens with "<>" rather than "" so adjacent words do not merge across gaps.
    text = SAFE.sub("<>", prompt)
    target = CHECKED if entities is None else entities
    try:
        hits = pii.analyzer().analyze(text, language="en", entities=target, score_threshold=pii.MIN_SCORE)
        return sorted({h.entity_type for h in hits if _is_leak(h.entity_type, text[h.start:h.end])})
    except Exception as e:  # noqa: BLE001 Scanner errors must block the call cleanly.
        return [f"SCANNER_ERROR:{type(e).__name__}"]
