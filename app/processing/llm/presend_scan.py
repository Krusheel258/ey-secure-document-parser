"""The last check before a prompt leaves: is any raw PII still in it? Same detectors as redaction (Presidio + Aadhaar
Verhoeff + PAN + phone + email + NER names). Tokens like <PERSON_1> are allowed. Any finding, or any scanner error,
blocks the call: fail closed."""
import re

from app.processing.privacy import pii

# our own safe output: tokens (<PERSON_1>) and masked Aadhaar (XXXX XXXX XXXX); NER would read "Aadhaar XXXX" as a name
SAFE = re.compile(r"<[A-Z_]+_\d+>|\bX{4}[ -]?X{4}[ -]?X{4}\b")
CHECKED = [e for e in pii.ENTITIES if pii.strategy(e) != "keep"]  # kept types (IFSC, pincode) stay on purpose


def findings(prompt: str) -> list[str]:
    """Entity types of raw PII found (empty = safe to send). Never returns the values themselves."""
    # a neutral "<>" (not ""): deleting a token would glue its label to the next words ("residing at - 560003, who…")
    text = SAFE.sub("<>", prompt)
    try:
        hits = pii.analyzer().analyze(text, language="en", entities=CHECKED, score_threshold=pii.MIN_SCORE)
    except Exception as e:  # noqa: BLE001 a broken scanner must never mean "nothing found"
        return [f"SCANNER_ERROR:{type(e).__name__}"]
    return sorted({h.entity_type for h in hits})
