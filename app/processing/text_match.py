"""Text-matching and nested tree transformation helpers shared across layers."""

import re
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any


def map_strings(node: Any, fn: Callable[[str], str], *, keys: bool = False) -> Any:
    """Recursively apply ``fn`` to every string leaf in ``node``."""
    if isinstance(node, str):
        return fn(node)
    if isinstance(node, list):
        return [map_strings(item, fn, keys=keys) for item in node]
    if isinstance(node, dict):
        return {
            (fn(k) if keys and isinstance(k, str) else k): map_strings(v, fn, keys=keys)
            for k, v in node.items()
        }
    return node


def any_of(words: Iterable[str], *, regex: bool = False) -> str:
    """Compile an alternation regex group matching any item in ``words``."""
    return "(?:" + "|".join(words if regex else map(re.escape, words)) + ")"


def find_word(word: str, text: str) -> re.Match | None:
    """Search for ``word`` as a standalone case-insensitive whole word."""
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE)


def words_in(words: Iterable[str], text: str) -> list[str]:
    """Return items from ``words`` that appear as whole words in ``text``."""
    return [w for w in words if find_word(w, text)]


def first_match(pattern: str, text: str, flags: int = re.IGNORECASE) -> str | None:
    """Return normalized text of the first match (group 1 if captured, else group 0)."""
    m = re.search(pattern, text, flags)
    return " ".join(m.group(1 if m.groups() else 0).split()).strip(" ,.;:-") if m else None


DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y", "%d %B %Y", "%d %b %Y",
                "%B %d %Y", "%b %d %Y", "%Y-%m-%d")


def iso_date(raw: str | None) -> str | None:
    """Indian day-first date as printed ("20th November, 2026", "09.12.2026") → "2026-11-20"; unparsed stays as is."""
    if not raw:
        return raw
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", raw.replace(",", " "), flags=re.IGNORECASE)
    text = " ".join(text.split()).title()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return raw
