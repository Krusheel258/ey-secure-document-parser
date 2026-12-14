"""Pre-send and post-response PII guard blocking accidental raw PII leakage."""

import re

from app.processing.privacy import pii, sensitivity

# Redaction tokens and fixed-width masks are expected outputs and excluded from leak checks.
# our own safe output: tokens (<PERSON_1>) and masked Aadhaar; NER would read "Aadhaar XXXX" as a name
SAFE = re.compile(rf"{pii.TOKEN_RE.pattern}|\bX{{4}}[ -]?X{{4}}[ -]?X{{4}}\b")
CHECKED = [e for e in pii.ENTITIES if pii.strategy(e) != "keep"]  # kept types (IFSC, pincode) stay on purpose


def raw_checked_entities() -> list[str]:
    """Return PII entity types checked even on ``PUBLIC`` raw-text calls."""
    not_personal = set(sensitivity.rules().not_personal)
    return [e for e in CHECKED if e not in not_personal]


def findings(prompt: str, entities: list[str] | None = None) -> list[str]:
    """Return sorted entity types detected in ``prompt``, failing closed on scanner errors."""
    # Replace safe tokens with "<>" rather than "" so adjacent words do not merge across gaps.
    # a neutral "<>" (not ""): deleting a token would glue its label to the next words ("residing at - 560003, who…")
    text = SAFE.sub("<>", prompt)
    target = CHECKED if entities is None else entities
    try:
        hits = pii.analyzer().analyze(text, language="en", entities=target, score_threshold=pii.MIN_SCORE)
    except Exception as e:  # noqa: BLE001 Scanner errors must block the call cleanly.
        return [f"SCANNER_ERROR:{type(e).__name__}"]
    return sorted({h.entity_type for h in hits})
