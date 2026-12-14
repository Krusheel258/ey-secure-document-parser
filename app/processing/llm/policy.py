"""Sensitivity-based routing policy governing outbound LLM payload eligibility."""

from app.domain.document import SensitivityLevel

# Brief §4.5: PUBLIC → raw; INTERNAL → redacted; CONFIDENTIAL → tokens only (our redacted text).
# RESTRICTED or anything else: no call (fail closed).
# shortcut: RESTRICTED gets no LLM at all; add a "local" route when a self-hosted provider exists
ROUTES = {
    SensitivityLevel.PUBLIC: "raw",
    SensitivityLevel.INTERNAL: "redacted",
    SensitivityLevel.CONFIDENTIAL: "redacted",
}


def route(sensitivity: SensitivityLevel) -> str | None:
    """Return ``'raw'``, ``'redacted'``, or ``None`` if external LLM calls are blocked."""
    return ROUTES.get(sensitivity)
