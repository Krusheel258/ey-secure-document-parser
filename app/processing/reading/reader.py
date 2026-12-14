"""PDF, image, and DOCX ingestion producing positioned words per page."""

from typing import NamedTuple

import pymupdf

from app.processing.reading import docx
from app.processing.reading.layout import A4_WIDTH_PT, layout
from app.processing.reading.ocr import ocr_words

MIN_TEXT_CHARS = 20  # less text than this on a page = a scan (a QR code or page number alone isn't a text layer)
SCAN_IMAGE_SHARE = 0.5  # one image covering half the page or more = a scanned page, whatever text sits on top
IMAGE_TYPES = {".png", ".jpg", ".jpeg"}


class PageWords(NamedTuple):
    """Word coordinates and optional deskew angle for a single PDF page."""

    rect: pymupdf.Rect  # page size in points
    words: list[tuple]  # PyMuPDF words (x0, y0, x1, y1, text, …) in page points
    ocr_angle: float | None  # None = read from the text layer; else OCR'd after rotating the page by this angle


def extract(content: bytes, file_type: str = ".pdf") -> tuple[list[str], str]:
    """Extract layout-preserved page strings and report read method."""
    pages, method = read(to_pdf(content, file_type))
    return [text_of(p) for p in pages], method


MAX_IMAGE_PIXELS = 50_000_000  # a 48 MP phone photo fits; a 12000 x 12000 PNG (165 KB, 1.4 GB decoded) doesn't
MAX_PAGES = 100  # OCR ~2.5 s/page: 100 pages stays well inside the queue's 10-min visibility


class TooLarge(ValueError):
    """Raised when an uploaded image or PDF exceeds safe pixel or page limits."""


def to_pdf(content: bytes, file_type: str) -> bytes:
    """Normalize DOCX, image, or rotated PDF uploads into upright PDF bytes."""
    if not content:
        raise ValueError("empty document")
    if file_type == ".docx":
        return docx.to_pdf(content)
    if file_type in IMAGE_TYPES:
        with pymupdf.open(stream=content, filetype=file_type.lstrip(".")) as img:
            if img.page_count < 1:
                raise ValueError("empty image")
            info = img[0].get_image_info()  # read from the header: nothing decoded yet
            if info and info[0]["width"] * info[0]["height"] > MAX_IMAGE_PIXELS:
                raise TooLarge("image pixels")
            return img.convert_to_pdf()
    with pymupdf.open(stream=content, filetype="pdf") as doc:
        if doc.page_count < 1:
            raise ValueError("empty pdf")
        if not any(page.rotation for page in doc):
            return content
        # Strip /Rotate metadata upfront so word boxes and rendered pixels share coordinates.
        for page in doc:
            page.remove_rotation()
        return doc.tobytes()


def read(pdf: bytes) -> tuple[list[PageWords], str]:
    """Read word coordinates from PDF text layers or deskewed OCR fallback."""
    pages, methods = [], set()
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        if doc.page_count > MAX_PAGES:
            raise TooLarge("pages")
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
    """Scale page words to A4 width and format layout-preserved text."""
    scale = A4_WIDTH_PT / page.rect.width if page.rect.width > 0 else 1.0
    return layout([(x0 * scale, y0 * scale, x1 * scale, y1 * scale, *rest) for x0, y0, x1, y1, *rest in page.words])
