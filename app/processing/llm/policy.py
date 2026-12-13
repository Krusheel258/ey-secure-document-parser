"""Which text of a document may go to an LLM, decided by its sensitivity (§4.5). Checked before every call."""

# PUBLIC: nothing private in it, the original text may go. CONFIDENTIAL / RESTRICTED: only the redacted text
# (PII already replaced by tokens like <PERSON_1>); the original never leaves. Anything else: no call (fail closed).
ROUTES = {"PUBLIC": "raw", "CONFIDENTIAL": "redacted", "RESTRICTED": "redacted"}


def route(sensitivity: str) -> str | None:
    return ROUTES.get(sensitivity)
