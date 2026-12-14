"""Composable scoring signals evaluated by the rule classifier."""

from dataclasses import dataclass
from typing import Protocol

from app.processing.classification.model import HEADING_LINES, DocumentContext, SignalScore
from app.processing.text_match import find_word, words_in

TITLE_WORDS = 8  # Maximum line length treated as a heading rather than body prose.


class Signal(Protocol):
    """Protocol for a single weighted classification signal."""

    name: str

    def score(self, ctx: DocumentContext) -> SignalScore:
        """Compute points and matched terms for ``ctx``."""
        ...


@dataclass(frozen=True)
class KeywordSignal:
    """Awards points once per distinct whole-word match found anywhere in text."""

    name: str
    terms: tuple[str, ...]
    weight: float

    def score(self, ctx: DocumentContext) -> SignalScore:
        """Count distinct term hits multiplied by signal weight."""
        hits = tuple(words_in(self.terms, ctx.text))
        return SignalScore(self.name, len(hits) * self.weight, hits)


@dataclass(frozen=True)
class HeadingSignal:
    """Awards a position-decayed bonus when an anchor appears in an early title line."""

    anchors: tuple[str, ...]
    bonus: float
    name: str = "heading"

    def score(self, ctx: DocumentContext) -> SignalScore:
        """Score the earliest short heading line containing a strong anchor."""
        for line_no, line in enumerate(ctx.heading):
            if len(line.split()) > TITLE_WORDS:
                continue
            if hits := tuple(a for a in self.anchors if find_word(a, line)):
                return SignalScore(self.name, round(self.bonus * (1 - line_no / HEADING_LINES), 2), hits)
        return SignalScore(self.name, 0.0)


@dataclass(frozen=True)
class LayoutSignal:
    """Weak penalty applied when page orientation or word density mismatches expectations."""

    orientation: str | None
    orientation_penalty: float
    min_words_per_page: float | None
    max_words_per_page: float | None
    density_penalty: float
    name: str = "layout"

    def score(self, ctx: DocumentContext) -> SignalScore:
        """Penalize out-of-range orientation or word density when layout metadata exists."""
        if ctx.layout is None:
            return SignalScore(self.name, 0.0)
        points, why = 0.0, []
        if self.orientation and ctx.layout.orientation != self.orientation:
            points += self.orientation_penalty
            why.append(f"not {self.orientation}")
        wpp = ctx.layout.words_per_page
        if (self.min_words_per_page and wpp < self.min_words_per_page) or (
                self.max_words_per_page and wpp > self.max_words_per_page):
            points += self.density_penalty
            why.append("word density out of range")
        return SignalScore(self.name, points, tuple(why))
