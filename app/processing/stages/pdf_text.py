"""PDF or image → text, page by page (PyMuPDF, D10). A page with a text layer is read directly (fast, exact);
a page without one (a scan, a photo) is OCR'd with Tesseract through PyMuPDF, which returns words with positions,
so everything after this step is the same for digital and scanned documents.

The text keeps each word's horizontal position: a word printed at x points starts at text column x / CHAR_PT.
So in a grid ("BILL DATE" over "05-12-2026") a label and the value under it share columns, which is how the
EB-bill stage tells which label a value belongs to."""

from typing import NamedTuple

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
SCAN_IMAGE_SHARE = 0.5  # one image covering half the page or more = a scanned page, whatever text sits on top
IMAGE_TYPES = {".png", ".jpg", ".jpeg"}
SKEW_ANGLES = [a / 4 for a in range(-12, 13)]  # -3° … +3° in quarter degrees: phone and flatbed scans
PROFILE_DPI = 40  # small render, enough to see text rows


class PageWords(NamedTuple):
    rect: pymupdf.Rect  # page size in points
    words: list[tuple]  # PyMuPDF words (x0, y0, x1, y1, text, …) in page points
    ocr_angle: float | None  # None = read from the text layer; else OCR'd after rotating the page by this angle


def extract(content: bytes, file_type: str = ".pdf") -> tuple[list[str], str]:
    """Returns (text per page, method: "pdf_text_layer", "ocr" or "mixed")."""
    pages, method = read(to_pdf(content, file_type))
    return [text_of(p) for p in pages], method


def to_pdf(content: bytes, file_type: str) -> bytes:
    """An image becomes a one-page PDF, so it takes the same path as a scanned PDF. MuPDF applies the photo's EXIF
    orientation (checked 12-14: a sideways phone photo OCRs fine), and later steps re-render pixels, so EXIF
    (GPS, device) never reaches the redacted copy.
    A rotated PDF page (/Rotate) is turned upright first: words and redaction boxes use unrotated coordinates,
    pixels use rotated ones, and mixing them would put boxes in the wrong place."""
    if file_type in IMAGE_TYPES:
        with pymupdf.open(stream=content, filetype=file_type.lstrip(".")) as img:
            return img.convert_to_pdf()
    with pymupdf.open(stream=content, filetype="pdf") as doc:
        if not any(page.rotation for page in doc):
            return content
        for page in doc:
            page.remove_rotation()
        return doc.tobytes()


def read(pdf: bytes) -> tuple[list[PageWords], str]:
    """Words with positions per page: the text layer if the page has one, else OCR. A page that is mostly one
    image is OCR'd even with a text layer: a copier's "searchable PDF" hides its own OCR text over the scan, and
    whatever that OCR missed is still printed in the pixels, so we read (and later redact) the pixels."""
    pages, methods = [], set()
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        for page in doc:
            words, angle = page.get_text("words"), None
            if sum(len(w[4]) for w in words) < MIN_TEXT_CHARS or _is_scan(page):
                words, angle = ocr_words(page)
            methods.add("pdf_text_layer" if angle is None else "ocr")
            pages.append(PageWords(page.rect, words, angle))
    return pages, methods.pop() if len(methods) == 1 else "mixed"


def _is_scan(page: pymupdf.Page) -> bool:
    return any(pymupdf.Rect(img["bbox"]).get_area() >= SCAN_IMAGE_SHARE * page.rect.get_area()
               for img in page.get_image_info())


def text_of(page: PageWords) -> str:
    scale = A4_WIDTH_PT / page.rect.width  # a 72-dpi phone photo is a 4000-point page: bring it to A4
    return layout([(x0 * scale, y0 * scale, x1 * scale, y1 * scale, *rest) for x0, y0, x1, y1, *rest in page.words])


def ocr_words(page: pymupdf.Page, angle: float | None = None) -> tuple[list[tuple], float]:
    """Straighten the page (or use the given angle), then OCR it. Words come back with positions on the
    straightened page."""
    if angle is None:
        angle = max(SKEW_ANGLES, key=lambda a: _row_sharpness(page, a))
    with pymupdf.open() as fixed:
        upright = upright_page(fixed, page, angle)
        # shortcut: English only; regional bills need Tesseract's tam/kan/mar packs and a language guess
        dpi = min(OCR_DPI, int(MAX_OCR_PX * 72 / max(upright.rect.width, upright.rect.height)))
        words = upright.get_text("words", textpage=upright.get_textpage_ocr(dpi=dpi, full=True, language="eng"))
    return [w for w in words if any(c.isalnum() for c in w[4])], angle  # dust and specks come back as "°", ":", "." alone


def upright_page(target: pymupdf.Document, page: pymupdf.Page, angle: float) -> pymupdf.Page:
    """A new page in `target` showing `page` rotated by `angle` (same size)."""
    upright = target.new_page(width=page.rect.width, height=page.rect.height)
    upright.show_pdf_page(upright.rect, page.parent, page.number, rotate=angle)
    return upright


def _row_sharpness(page: pymupdf.Page, angle: float) -> float:
    """Projection profile: count the dark pixels in each pixel row. When text lines are level, rows are either
    full of ink or empty, so the counts vary most; tilted lines smear ink across rows. Highest variance = level."""
    with pymupdf.open() as tmp:
        pix = upright_page(tmp, page, angle).get_pixmap(dpi=PROFILE_DPI, colorspace=pymupdf.csGRAY)
    rows = 255 - np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
    return float(rows.sum(axis=1, dtype=np.int64).var())


def layout(words: list[tuple]) -> str:
    """PyMuPDF words (x0, y0, x1, y1, text, …) → lines top to bottom, words placed at their x column."""
    out = []
    for line in lines(words):
        text, prev_x1 = "", None
        for x0, _, x1, _, word, *_ in line:
            if prev_x1 is not None and x0 - prev_x1 < WORD_GAP_PT:
                text += " " + word  # same phrase: one space, so "Fixed Charges" stays matchable
            else:
                # a column gap is always 2+ spaces, so it never looks like the space inside a phrase
                text = text.ljust(max(round(x0 / CHAR_PT), len(text) + 2 if text else 0)) + word
            prev_x1 = x1
        out.append(text)
    return "\n".join(out)


def lines(words: list[tuple], same_line_pt: float = SAME_LINE_PT) -> list[list[tuple]]:
    """Words grouped into lines (same baseline), top to bottom, each line left to right: reading order."""
    out: list[list[tuple]] = []
    for word in sorted(words, key=lambda w: (w[3], w[0])):
        if out and abs(out[-1][0][3] - word[3]) < same_line_pt:
            out[-1].append(word)
        else:
            out.append([word])
    return [sorted(line, key=lambda w: w[0]) for line in out]
