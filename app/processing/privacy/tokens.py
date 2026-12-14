"""Per-document pseudonymization tokens and authorized rehydration helpers."""

import re
from collections import Counter

from app.processing.text_match import map_strings

REMOVED = "[REMOVED]"
TOKEN_RE = re.compile(r"<([A-Z_]+)_\d+>")


def token_type(token: str) -> str:
    """Extract entity name from a token such as ``<PERSON_1>``."""
    m = TOKEN_RE.fullmatch(token)
    if not m:
        raise ValueError(f"invalid token: {token!r}")
    return m.group(1)


class Tokens:
    """Per-document deterministic pseudonymizer tracking originals and visual redactions."""

    def __init__(self) -> None:
        """Initialize token tables and detected entity sets for a single document."""
        self.originals: dict[str, str] = {}
        self.hidden: dict[str, str] = {}
        self._by_value: dict[tuple[str, str], str] = {}
        self._next = Counter()
        self.found: set[str] = set()  # entity types seen in this document (drives its sensitivity)
        self.keep: set[str] = set()  # known non-personal names in this document (the matched board's own names)

    def tokenize(self, entity: str, value: str) -> str:
        """Assign or reuse a deterministic per-document token like ``<PERSON_1>``."""
        if (typed := self.hidden.get(value.strip(), "")).startswith("<"):
            return typed  # first typing wins: a label already said what this is; NER's later guess doesn't re-type it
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


def restore_tokens(node, originals: dict[str, str]):
    """Replace all vault tokens across nested result structures with original values."""
    return map_strings(node, lambda s: TOKEN_RE.sub(lambda m: originals.get(m[0], m[0]), s))
