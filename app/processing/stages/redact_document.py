"""The document itself, redacted: a PDF a person can open and share, with every hidden value gone.

Uses what the PII stage already decided (`Tokens.hidden`: value as found → what replaced it) and where the
text stage found each word, so nothing is detected twice and the file matches the JSON result.
- Digital page: PyMuPDF redaction. It DELETES the text (and image pixels) under each box and writes the token
  there. A black rectangle drawn on top would leave the text selectable underneath: the classic redaction leak.
- Scanned page or photo: the straightened page (the one OCR read, so word boxes line up exactly) is rendered to
  pixels, the boxes are painted black, and only that flat image goes in the output: no hidden layer at all.
Fail closed: if any hidden value can't be found on any page, no file is produced (a file that looks redacted but
isn't is worse than none). The new PDF also drops the original's metadata (author, title can hold names)."""

import re

import pymupdf

from app.processing.stages.pdf_text import A4_WIDTH_PT, MAX_OCR_PX, SAME_LINE_PT, PageWords, lines, upright_page

REDACT_DPI = 150  # output scans: readable, ~5x smaller than the 300 dpi OCR render
PAD_PT = 1.0  # boxes grow a little: OCR word boxes hug the ink, and anti-aliased edges must not survive
MIN_FALLBACK_CHARS = 3  # a lone word matched outside its phrase must be at least this long ("Rd" would hit too much)


def redact(pdf: bytes, pages: list[PageWords], hidden: dict[str, str]) -> tuple[bytes | None, dict]:
    """Returns (redacted PDF or None, trace step)."""
    boxes: list[list[tuple[pymupdf.Rect, str]]] = [[] for _ in pages]  # per page: (box, label written on it)
    missing = [v for v in hidden if not _locate(v, hidden[v], pages, boxes)]
    if missing:
        return None, {"stage": "redact_document", "produced": False,
                      "reason": f"{len(missing)} hidden value(s) could not be located on the page"}  # never the values
    out = pymupdf.open()
    with pymupdf.open(stream=pdf, filetype="pdf") as src:
        for number, (page, page_boxes) in enumerate(zip(pages, boxes)):
            if page.ocr_angle is None:
                _redact_digital(out, src, number, page_boxes)
            else:
                _redact_scanned(out, src[number], page, page_boxes)
    data = out.tobytes(garbage=4, deflate=True)  # garbage=4: drop the removed text's objects from the file too
    out.close()
    return data, {"stage": "redact_document", "produced": True, "boxes": sum(map(len, boxes)),
                  "methods": sorted({"pdf_redaction" if p.ocr_angle is None else "flattened_image" for p in pages})}


def _locate(value: str, label: str, pages: list[PageWords], boxes: list[list]) -> bool:
    """Find the value as a run of consecutive words in reading order; if the run isn't there (an address that
    wraps across two lines, a column gap OCR split), black out each of its longer words wherever they appear:
    over-redacting a street name is the safe side."""
    wanted = [w for w in map(_norm, value.split()) if w]
    if not wanted:
        return True
    found = False
    for page, page_boxes in zip(pages, boxes):
        same_line = SAME_LINE_PT * page.rect.width / A4_WIDTH_PT  # line grouping is tuned in A4 points
        words = [w for line in lines(page.words, same_line) for w in line]
        normed = [_norm(w[4]) for w in words]
        for i in range(len(words) - len(wanted) + 1):
            if all(want in normed[i + j] for j, want in enumerate(wanted)):
                page_boxes.extend(_joined(words[i:i + len(wanted)], label, same_line))
                found = True
    if found:
        return True
    for page, page_boxes in zip(pages, boxes):
        for w in page.words:
            if any(len(want) >= MIN_FALLBACK_CHARS and want in _norm(w[4]) for want in wanted):
                page_boxes.append((_box(w), ""))
                found = True
    return found


def _redact_digital(out: pymupdf.Document, src: pymupdf.Document, number: int, page_boxes: list) -> None:
    out.insert_pdf(src, from_page=number, to_page=number)
    page = out[-1]
    for box, label in page_boxes:
        page.add_redact_annot(box, text=label, fontsize=6, fill=(0, 0, 0), text_color=(1, 1, 1))
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS)


def _redact_scanned(out: pymupdf.Document, src_page: pymupdf.Page, page: PageWords, page_boxes: list) -> None:
    dpi = min(REDACT_DPI, int(MAX_OCR_PX * 72 / max(page.rect.width, page.rect.height)))
    with pymupdf.open() as tmp:
        pix = upright_page(tmp, src_page, page.ocr_angle).get_pixmap(dpi=dpi)
    zoom = pymupdf.Matrix(dpi / 72, dpi / 72)
    for box, _ in page_boxes:
        pix.set_rect((box * zoom).irect & pix.irect, (0,) * pix.n)  # black, whatever the colour space
    new = out.new_page(width=page.rect.width, height=page.rect.height)
    new.insert_image(new.rect, pixmap=pix)
    for box, label in page_boxes:
        if label:
            new.insert_text((box.x0 + 1, box.y1 - 2), label, fontsize=min(6, box.height * 0.6), color=(1, 1, 1))


def _joined(run: list[tuple], label: str, same_line: float) -> list[tuple[pymupdf.Rect, str]]:
    """One box per line of the run (not per word), so the token fits and reads as one value."""
    out: list[tuple[pymupdf.Rect, str]] = []
    for word in run:
        if out and abs(out[-1][0].y1 - _box(word).y1) < same_line:
            out[-1] = (out[-1][0] | _box(word), out[-1][1])
        else:
            out.append((_box(word), "" if out else label))
    return out


def _box(word: tuple) -> pymupdf.Rect:
    return pymupdf.Rect(word[:4]) + (-PAD_PT, -PAD_PT, PAD_PT, PAD_PT)


def _norm(text: str) -> str:
    return re.sub(r"\W", "", text.lower())
