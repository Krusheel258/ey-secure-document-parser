"""Which text of a document may go to an LLM, decided by its sensitivity (§4.5). Checked before every call."""

# The brief's table (REQUIREMENTS §4.5), as written: PUBLIC → raw text; INTERNAL → redacted; CONFIDENTIAL →
# pseudonymized text (our redacted text: PII replaced by tokens like <PERSON_1>). RESTRICTED → local model only, or
# no LLM: we have no local model yet, so no call. Anything else: no call (fail closed).
# shortcut: RESTRICTED gets no LLM at all; add a "local" route when an Ollama provider exists
ROUTES = {"PUBLIC": "raw", "INTERNAL": "redacted", "CONFIDENTIAL": "redacted"}


def route(sensitivity: str) -> str | None:
    return ROUTES.get(sensitivity)
