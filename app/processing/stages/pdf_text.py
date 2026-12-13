"""Digital PDF → text, page by page (PyMuPDF, D10). Scanned pages have no text layer: OCR comes in loop 3."""

import pymupdf


def extract(content: bytes) -> list[str]:
    with pymupdf.open(stream=content, filetype="pdf") as doc:
        return [page.get_text(sort=True) for page in doc]  # sort: top-to-bottom, left-to-right reading order
