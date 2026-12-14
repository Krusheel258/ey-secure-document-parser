"""OCR for pages without a text layer: straighten the page (projection profile), then Tesseract through PyMuPDF."""
import numpy as np
import pymupdf

OCR_DPI = 300  # Tesseract's sweet spot for printed text; lower loses small digits
MAX_OCR_PX = 4000  # longest side of the OCR render: a photo's page is as many points as it has pixels, so 300 dpi
                   # of a 4096 px photo would be ~17000 px (~500 MB); uploads are untrusted, so cap the memory
SKEW_ANGLES = [a / 4 for a in range(-12, 13)]  # -3° … +3° in quarter degrees: phone and flatbed scans
PROFILE_DPI = 40  # small render, enough to see text rows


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
    # dust and specks come back as "°", ":", "." alone
    return [w for w in words if any(c.isalnum() for c in w[4])], angle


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
