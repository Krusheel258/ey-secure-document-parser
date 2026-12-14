"""Deskewing and Tesseract OCR extraction for image-only or scanned pages."""

import time
from collections.abc import Callable

import numpy as np
import pymupdf

OCR_DPI = 300  # Tesseract's sweet spot for printed text; lower loses small digits
# longest side of the OCR render: a photo's page is as many points as it has pixels, so 300 dpi of a 4096 px photo
# would be ~17000 px (~500 MB); uploads are untrusted, so cap the memory
MAX_OCR_PX = 4000
SKEW_ANGLES = [a / 4 for a in range(-12, 13)]  # -3° … +3° in quarter degrees: phone and flatbed scans
PROFILE_DPI = 40  # small render, enough to see text rows
OCR_BACKOFF_S = (0.2, 0.5)


def _ocr_textpage(upright: pymupdf.Page, dpi: int, sleep: Callable[[float], None] = time.sleep):
    for wait in (*OCR_BACKOFF_S, None):
        try:
            # English OCR only; add regional Tesseract traineddata packs to expand languages.
            return upright.get_textpage_ocr(dpi=dpi, full=True, language="eng")
        except (RuntimeError, OSError):
            if wait is None:
                raise
            sleep(wait)
    raise RuntimeError("OCR unreachable")


def ocr_words(page: pymupdf.Page, angle: float | None = None,
              sleep: Callable[[float], None] = time.sleep) -> tuple[list[tuple], float]:
    """Deskew ``page`` if ``angle`` is omitted, run OCR, and return word tuples and angle."""
    if angle is None:
        angle = max(SKEW_ANGLES, key=lambda a: _row_sharpness(page, a))
    with pymupdf.open() as fixed:
        upright = upright_page(fixed, page, angle)
        # shortcut: English only; regional bills need Tesseract's tam/kan/mar packs and a language guess
        dpi = min(OCR_DPI, int(MAX_OCR_PX * 72 / max(upright.rect.width, upright.rect.height)))
        words = upright.get_text("words", textpage=_ocr_textpage(upright, dpi, sleep=sleep))
    # dust and specks come back as "°", ":", "." alone
    return [w for w in words if any(c.isalnum() for c in w[4])], angle


def upright_page(target: pymupdf.Document, page: pymupdf.Page, angle: float) -> pymupdf.Page:
    """Render ``page`` rotated by ``angle`` into a new page on ``target``."""
    upright = target.new_page(width=page.rect.width, height=page.rect.height)
    upright.show_pdf_page(upright.rect, page.parent, page.number, rotate=angle)
    return upright


def _row_sharpness(page: pymupdf.Page, angle: float) -> float:
    with pymupdf.open() as tmp:
        pix = upright_page(tmp, page, angle).get_pixmap(dpi=PROFILE_DPI, colorspace=pymupdf.csGRAY)
    rows = 255 - np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
    return float(rows.sum(axis=1, dtype=np.int64).var())
