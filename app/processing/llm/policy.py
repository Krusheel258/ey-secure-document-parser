"""Sensitivity-based routing policy governing outbound LLM payload eligibility."""

from app.domain.document import SensitivityLevel

# RESTRICTED documents are omitted so they fail closed without external LLM calls.
ROUTES = {
    SensitivityLevel.PUBLIC: "raw",
    SensitivityLevel.INTERNAL: "redacted",
    SensitivityLevel.CONFIDENTIAL: "redacted",
}


def route(sensitivity: SensitivityLevel) -> str | None:
    """Return ``'raw'``, ``'redacted'``, or ``None`` if external LLM calls are blocked."""
    return ROUTES.get(sensitivity)
