"""Convert positioned PDF words into column-aligned layout text."""

A4_WIDTH_PT = 595.0  # every page is scaled to this width first, so the point sizes below mean the same everywhere
CHAR_PT = 4.0  # page points per text column
SAME_LINE_PT = 3.0  # words whose baselines differ by less than this are on one line
WORD_GAP_PT = 10.0  # smaller = the space inside a phrase ("Fixed Charges"; OCR spaces words loosely); bigger = a column


def layout(words: list[tuple]) -> str:
    """Render PyMuPDF word tuples into reading-order lines preserving column indentation."""
    out = []
    for line in lines(words):
        text, prev_x1 = "", None
        for x0, _, x1, _, word, *_ in line:
            if prev_x1 is not None and x0 - prev_x1 < WORD_GAP_PT:
                text += " " + word  # same phrase: one space, so "Fixed Charges" stays matchable
            else:
                # Pad column gaps to at least 2 spaces so multi-word phrases do not glue together.
                # a column gap is always 2+ spaces, so it never looks like the space inside a phrase
                text = text.ljust(max(round(x0 / CHAR_PT), len(text) + 2 if text else 0)) + word
            prev_x1 = x1
        out.append(text)
    return "\n".join(out)


def lines(words: list[tuple], same_line_pt: float = SAME_LINE_PT) -> list[list[tuple]]:
    """Group PyMuPDF word tuples into top-to-bottom baselines sorted left-to-right."""
    out: list[list[tuple]] = []
    for word in sorted(words, key=lambda w: (w[3], w[0])):
        if out and abs(out[-1][0][3] - word[3]) < same_line_pt:
            out[-1].append(word)
        else:
            out.append([word])
    return [sorted(line, key=lambda w: w[0]) for line in out]
