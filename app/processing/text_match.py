"""Small text-matching helpers shared by classification, extraction and privacy, so each job is written once."""
import re
from collections.abc import Iterable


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
