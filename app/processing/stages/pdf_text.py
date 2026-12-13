"""PDF or image → text, page by page (PyMuPDF, D10). A page with a text layer is read directly (fast, exact);
a page without one (a scan, a photo) is OCR'd with Tesseract through PyMuPDF, which returns words with positions,
so everything after this step is the same for digital and scanned documents.

The text keeps each word's horizontal position: a word printed at x points starts at text column x / CHAR_PT.
So in a grid ("BILL DATE" over "05-12-2026") a label and the value under it share columns, which is how the
EB-bill stage tells which label a value belongs to."""

import numpy as np
import pymupdf

A4_WIDTH_PT = 595.0  # every page is scaled to this width first, so the point sizes below mean the same everywhere
CHAR_PT = 4.0  # page points per text column
SAME_LINE_PT = 3.0  # words whose baselines differ by less than this are on one line
WORD_GAP_PT = 10.0  # a smaller gap is the space inside a phrase ("Fixed Charges"; OCR spaces words loosely), a bigger one is a column gap
MIN_TEXT_CHARS = 20  # less text than this on a page = a scan (a QR code or page number alone isn't a text layer)
OCR_DPI = 300  # Tesseract's sweet spot for printed text; lower loses small digits
MAX_OCR_PX = 4000  # longest side of the OCR render: a photo's page is as many points as it has pixels, so 300 dpi
                   # of a 4096 px photo would be ~17000 px (~500 MB); uploads are untrusted, so cap the memory
IMAGE_TYPES = {".png", ".jpg", ".jpeg"}
SKEW_ANGLES = [a / 4 for a in range(-12, 13)]  # -3° … +3° in quarter degrees: phone and flatbed scans
PROFILE_DPI = 40  # small render, enough to see text rows


def extract(content: bytes, file_type: str = ".pdf") -> tuple[list[str], str]:
    """Returns (text per page, method: "pdf_text_layer", "ocr" or "mixed")."""
    if file_type in IMAGE_TYPES:  # an image becomes a one-page PDF, so it takes the same path as a scanned PDF
        with pymupdf.open(stream=content, filetype=file_type.lstrip(".")) as img:
            content = img.convert_to_pdf()
    pages, methods = [], set()
    with pymupdf.open(stream=content, filetype="pdf") as doc:
        for page in doc:
            words = page.get_text("words")
            if sum(len(w[4]) for w in words) < MIN_TEXT_CHARS:
                words = ocr_words(page)
                methods.add("ocr")
            else:
                methods.add("pdf_text_layer")
            scale = A4_WIDTH_PT / page.rect.width  # a 72-dpi phone photo is a 4000-point page: bring it to A4
            pages.append(layout([(x0 * scale, y0 * scale, x1 * scale, y1 * scale, *rest)
                                 for x0, y0, x1, y1, *rest in words]))
    return pages, methods.pop() if len(methods) == 1 else "mixed"


def ocr_words(page: pymupdf.Page) -> list[tuple]:
    """Straighten the page, then OCR it. Words come back with positions, like a text layer."""
    angle = max(SKEW_ANGLES, key=lambda a: _row_sharpness(page, a))
    with pymupdf.open() as fixed:
        upright = fixed.new_page(width=page.rect.width, height=page.rect.height)
        upright.show_pdf_page(upright.rect, page.parent, page.number, rotate=angle)
        # shortcut: English only; regional bills need Tesseract's tam/kan/mar packs and a language guess
        dpi = min(OCR_DPI, int(MAX_OCR_PX * 72 / max(upright.rect.width, upright.rect.height)))
        words = upright.get_text("words", textpage=upright.get_textpage_ocr(dpi=dpi, full=True, language="eng"))
    return [w for w in words if any(c.isalnum() for c in w[4])]  # dust and specks come back as "°", ":", "." alone


def _row_sharpness(page: pymupdf.Page, angle: float) -> float:
    """Projection profile: count the dark pixels in each pixel row. When text lines are level, rows are either
    full of ink or empty, so the counts vary most; tilted lines smear ink across rows. Highest variance = level."""
    with pymupdf.open() as tmp:
        view = tmp.new_page(width=page.rect.width, height=page.rect.height)
        view.show_pdf_page(view.rect, page.parent, page.number, rotate=angle)
        pix = view.get_pixmap(dpi=PROFILE_DPI, colorspace=pymupdf.csGRAY)
    rows = 255 - np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
    return float(rows.sum(axis=1, dtype=np.int64).var())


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
