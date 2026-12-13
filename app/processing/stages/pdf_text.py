"""Digital PDF → text, page by page (PyMuPDF, D10). Scanned pages have no text layer: OCR comes in loop 3.

The text keeps each word's horizontal position: a word printed at x points starts at text column x / CHAR_PT.
So in a grid ("BILL DATE" over "05-12-2026") a label and the value under it share columns, which is how the
EB-bill stage tells which label a value belongs to."""

import pymupdf

CHAR_PT = 4.0  # page points per text column
SAME_LINE_PT = 3.0  # words whose baselines differ by less than this are on one line
WORD_GAP_PT = 6.0  # a smaller gap is the space inside a phrase ("Fixed Charges"), a bigger one is a column gap


def extract(content: bytes) -> list[str]:
    with pymupdf.open(stream=content, filetype="pdf") as doc:
        return [layout(page.get_text("words")) for page in doc]


def layout(words: list[tuple]) -> str:
    """PyMuPDF words (x0, y0, x1, y1, text, …) → lines top to bottom, words placed at their x column."""
    lines: list[list[tuple]] = []
    for word in sorted(words, key=lambda w: (w[3], w[0])):
        if lines and abs(lines[-1][0][3] - word[3]) < SAME_LINE_PT:
            lines[-1].append(word)
        else:
            lines.append([word])
    out = []
    for line in lines:
        text, prev_x1 = "", None
        for x0, _, x1, _, word, *_ in sorted(line, key=lambda w: w[0]):
            if prev_x1 is not None and x0 - prev_x1 < WORD_GAP_PT:
                text += " " + word  # same phrase: one space, so "Fixed Charges" stays matchable
            else:
                # a column gap is always 2+ spaces, so it never looks like the space inside a phrase
                text = text.ljust(max(round(x0 / CHAR_PT), len(text) + 2 if text else 0)) + word
            prev_x1 = x1
        out.append(text)
    return "\n".join(out)
