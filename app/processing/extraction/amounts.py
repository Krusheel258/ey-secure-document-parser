"""Indian currency amount parsing and Indian number-word conversion."""

import re
from decimal import Decimal, InvalidOperation

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
SMALL = {w: i for i, w in enumerate(ONES)} | {w: 10 * i for i, w in enumerate(TENS) if w}
SCALES = {"thousand": 1_000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000,
          "crore": 10_000_000, "crores": 10_000_000}
FILLER = {"rupees", "rupee", "only", "and", "rs", "inr"}


def figures(text: str) -> Decimal | None:
    """Parse a formatted numeric currency amount into a ``Decimal``."""
    m = re.search(r"\d[\d,]*(?:\.\d+)?", text)
    try:
        return Decimal(m[0].replace(",", "")) if m else None
    except InvalidOperation:
        return None


def words_to_number(text: str) -> int | None:
    """Convert Indian number words (thousand/lakh/crore) to an integer, or ``None``."""
    total = current = 0
    seen = False
    for w in re.findall(r"[a-z]+", text.lower().replace("-", " ")):
        if w in FILLER:
            continue
        if w in SMALL:
            current += SMALL[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w in SCALES:
            total += (current or 1) * SCALES[w]
            current = 0
        else:
            return None
        seen = True
    return total + current if seen else None


def number_to_words(n: int) -> str:
    """Format an integer into English Indian-numbering words."""
    def below_hundred(x: int) -> list[str]:
        return [ONES[x]] if x < 20 else [TENS[x // 10]] + ([ONES[x % 10]] if x % 10 else [])

    def below_thousand(x: int) -> list[str]:
        out = [ONES[x // 100], "hundred"] if x >= 100 else []
        return out + (below_hundred(x % 100) if x % 100 else [])

    if n == 0:
        return "Zero"
    words = []
    for scale, size in (("crore", 10_000_000), ("lakh", 100_000), ("thousand", 1_000)):
        if n >= size:
            words += below_hundred(n // size) if n // size < 100 else below_thousand(n // size)
            words.append(scale)
            n %= size
    words += below_thousand(n) if n else []
    return " ".join(w.capitalize() for w in words)


if __name__ == "__main__":  # self-check: python -m app.processing.extraction.amounts
    for n in (0, 7, 45, 100, 1_234_567, 45_00_000, 1_02_03_004, 99_99_99_999):
        assert words_to_number(number_to_words(n)) == n, n
    assert words_to_number("Rupees Twelve Lakh Thirty-Four Thousand Five Hundred and Sixty-Seven only") == 1234567
    assert figures("Rs. 12,34,567.00/-") == Decimal("1234567.00")
    assert words_to_number("Rupees Forty Five Lakhs Fiftee only") is None
    print("ok")
