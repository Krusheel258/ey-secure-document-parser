"""Scoring strategies. Each signal looks at one kind of evidence and returns points; a type's score is the sum of
its signals. A new kind of evidence = a new Signal class + its block in the profile, no change to the classifier."""
from dataclasses import dataclass
from typing import Protocol

from app.processing.classification.model import HEADING_LINES, DocumentContext, SignalScore
from app.processing.text_match import find_word, words_in

TITLE_WORDS = 8  # "Bangalore Electricity Supply Company Limited (BESCOM)" is 6


class Signal(Protocol):
    name: str

    def score(self, ctx: DocumentContext) -> SignalScore: ...


@dataclass(frozen=True)
class KeywordSignal:
    """Each DIFFERENT term found anywhere counts once (whole words, case ignored): repeating "vendor" twenty
    times is not twenty clues. Negative groups use a negative weight."""
    name: str
    terms: tuple[str, ...]
    weight: float

    def score(self, ctx: DocumentContext) -> SignalScore:
        hits = tuple(words_in(self.terms, ctx.text))
        return SignalScore(self.name, len(hits) * self.weight, hits)


@dataclass(frozen=True)
class HeadingSignal:
    """An anchor in a title line is the strongest clue, and the earlier the line the stronger.
    Bonus × (1 − line / HEADING_LINES). A title is short: "...owner under a sale deed" in a notice's opening
    sentence is a mention, not a heading."""
    anchors: tuple[str, ...]
    bonus: float
    name: str = "heading"

    def score(self, ctx: DocumentContext) -> SignalScore:
        for line_no, line in enumerate(ctx.heading):
            if len(line.split()) > TITLE_WORDS:
                continue
            if hits := tuple(a for a in self.anchors if find_word(a, line)):
                return SignalScore(self.name, round(self.bonus * (1 - line_no / HEADING_LINES), 2), hits)
        return SignalScore(self.name, 0.0)


@dataclass(frozen=True)
class LayoutSignal:
    """Weak prior from page shape: a penalty when the page looks unlike the type (a 600-word page is not a bill
    form). No layout known (text-only input) → 0."""
    orientation: str | None
    orientation_penalty: float
    min_words_per_page: float | None
    max_words_per_page: float | None
    density_penalty: float
    name: str = "layout"

    def score(self, ctx: DocumentContext) -> SignalScore:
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
