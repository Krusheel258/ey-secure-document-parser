"""Small text-matching and tree-walking helpers shared across processing and service layers."""
import re
from collections.abc import Callable, Iterable
from typing import Any


def map_strings(node: Any, fn: Callable[[str], str], *, keys: bool = False) -> Any:
    """Apply `fn` to every string in nested dicts/lists; optionally transform dict keys too."""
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
    """Word list → one regex alternation "(?:a|b|c)". Words are literal unless the rule file says they are
    regex pieces (`regex=True`, e.g. 'sq\\.?\\s*ft')."""
    return "(?:" + "|".join(words if regex else map(re.escape, words)) + ")"


def find_word(word: str, text: str) -> re.Match | None:
    """Whole words only, case ignored: "lien" must not match inside "client"."""
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE)


def words_in(words: Iterable[str], text: str) -> list[str]:
    return [w for w in words if find_word(w, text)]


def first_match(pattern: str, text: str, flags: int = re.IGNORECASE) -> str | None:
    """The first match's group 1 (or the whole match), on one line, without the separators around it."""
    m = re.search(pattern, text, flags)
    return " ".join(m.group(1 if m.groups() else 0).split()).strip(" ,.;:-") if m else None
