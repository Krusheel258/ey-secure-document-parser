"""The document itself, redacted: a PDF a person can open and share, with every hidden value gone.

Uses what the PII stage already decided (`Tokens.hidden`: value as found → what replaced it) and where the
text stage found each word, so nothing is detected twice and the file matches the JSON result.
- Digital page: PyMuPDF redaction. It DELETES the text (and image pixels) under each box and writes the token
  there. A black rectangle drawn on top would leave the text selectable underneath: the classic redaction leak.
- Scanned page or photo: the straightened page (the one OCR read, so word boxes line up exactly) is rendered to
  pixels, the boxes are painted black, and only that flat image goes in the output: no hidden layer at all.
Fail closed, twice: no file if a hidden value can't be found on the page, and no file if, after saving, the value
can still be read from the output (text layer, or OCR again for scans). A file that looks redacted but isn't is
worse than none. `scrub()` strips what else can carry text: metadata, links, annotations, forms, attachments, JS.
"""

import re

import pymupdf

from app.processing.reading.layout import A4_WIDTH_PT, SAME_LINE_PT, lines
from app.processing.reading.ocr import MAX_OCR_PX, ocr_words, upright_page
from app.processing.reading.reader import PageWords

REDACT_DPI = 150  # output scans: readable, ~5x smaller than the 300 dpi OCR render
PAD_PT = 2.0  # boxes grow slightly: OCR word boxes hug ink, and anti-aliased edges must not survive
MIN_FALLBACK_CHARS = 3  # shorter words match only whole words, and never alone outside their phrase ("Rd", "Se")


def redact(pdf: bytes, pages: list[PageWords], hidden: dict[str, str]) -> tuple[bytes | None, dict]:
    """Returns (redacted PDF or None, trace step)."""
    boxes: list[list[tuple[pymupdf.Rect, str]]] = [[] for _ in pages]  # per page: (box, label written on it)
    missing = [v for v in hidden if not _locate(v, hidden[v], pages, boxes)]
    if missing:
        return None, _not_made(f"{len(missing)} hidden value(s) could not be located on the page")  # never the values
    out = pymupdf.open()
    redact_images = bool(hidden)
    with pymupdf.open(stream=pdf, filetype="pdf") as src:
        for number, (page, page_boxes) in enumerate(zip(pages, boxes)):
            if page.ocr_angle is None:
                _redact_digital(out, src, number, page_boxes, redact_images=redact_images)
            else:
                _redact_scanned(out, src[number], page, page_boxes)
    # links, annotations, form fields, attachments, JavaScript, thumbnails, metadata, invisible text: none of it
    # is needed in a redacted copy, and each can carry the original's text
    out.scrub()
    data = out.tobytes(garbage=4, deflate=True)  # full rewrite: removed objects are dropped, no incremental history
    out.close()
    if leaked := _still_readable(data, pages, hidden):
        return None, _not_made(f"verification read {leaked} hidden value(s) in the output")
    return data, {"stage": "redact_document", "produced": True, "verified": True, "boxes": sum(map(len, boxes)),
                  "methods": sorted({"pdf_redaction" if p.ocr_angle is None else "flattened_image" for p in pages})}


def _not_made(reason: str) -> dict:
    return {"stage": "redact_document", "produced": False, "reason": reason}


def _still_readable(data: bytes, pages: list[PageWords], hidden: dict[str, str]) -> int:
    """Check the saved bytes the way someone with the file would: the text layer of every page, and OCR again for
    scanned pages (a box that missed a glyph, or a word the first OCR misread and this one reads, shows up here).
    Returns how many hidden values can still be read."""
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        # built upright: no skew search
        found = [doc[i].get_text("words") if p.ocr_angle is None else ocr_words(doc[i], angle=0)[0]
                 for i, p in enumerate(pages)]
    # shortcut: values under 3 characters ("Ro", a shard of a masked email) are redacted but not verified: OCR reads
    # 2-letter shards in every smudge, so a check would only ever cry wolf; a stronger NER model stops making them
    checkable = [v for v in hidden if len("".join(_wanted(v))) >= MIN_FALLBACK_CHARS]
    return sum(any(_runs(words, value, page.rect.width) for words, page in zip(found, pages)) for value in checkable)


def _locate(value: str, label: str, pages: list[PageWords], boxes: list[list]) -> bool:
    """Find the value as a run of consecutive words in reading order; if the run isn't there (an address that
    wraps across two lines, a column gap OCR split), black out each of its longer words wherever they appear:
    over-redacting a street name is the safe side."""
    if not _wanted(value):
        return True
    found = False
    for page, page_boxes in zip(pages, boxes):
        for run in _runs(page.words, value, page.rect.width):
            page_boxes.extend(_joined(run, label, _same_line(page.rect.width)))
            found = True
    if found:
        return True
    for page, page_boxes in zip(pages, boxes):
        for w in page.words:
            if any(len(want) >= MIN_FALLBACK_CHARS and want in _norm(w[4]) for want in _wanted(value)):
                page_boxes.append((_box(w), ""))
                found = True
    return found


def _runs(words: list[tuple], value: str, page_width: float) -> list[list[tuple]]:
    """Every place the value's words appear consecutively, in reading order (each word may sit inside a longer
    one: "Sharma," or "Name:Priya")."""
    wanted = _wanted(value)
    flat = [w for line in lines(words, _same_line(page_width)) for w in line]
    normed = [_norm(w[4]) for w in flat]
    return [flat[i:i + len(wanted)] for i in range(len(flat) - len(wanted) + 1)
            if wanted and all(_matches(want, normed[i + j]) for j, want in enumerate(wanted))]


def _matches(want: str, word: str) -> bool:
    # inside a word only when long enough to mean something: "se" is inside "geese" and every OCR smudge
    return want in word if len(want) >= MIN_FALLBACK_CHARS else want == word


def _wanted(value: str) -> list[str]:
    return [w for w in map(_norm, value.split()) if w]


def _same_line(page_width: float) -> float:
    return SAME_LINE_PT * page_width / A4_WIDTH_PT  # line grouping is tuned in A4 points


def _redact_digital(out: pymupdf.Document, src: pymupdf.Document, number: int, page_boxes: list,
                    redact_images: bool = False) -> None:
    # page content only: annotations, links and form widgets can hold the original text (and half-copied ones
    # break scrub)
    out.insert_pdf(src, from_page=number, to_page=number, links=False, annots=False, widgets=False)
    page = out[-1]
    for box, label in page_boxes:
        page.add_redact_annot(box, text=label, fontsize=6, fill=(0, 0, 0), text_color=(1, 1, 1))
    # Embedded images on digital pages (QR codes, barcodes, signatures, passport photos) are not OCR'd
    # when < 50% of the page, so blank them on every page when redacting PII to prevent image-channel leaks.
    if redact_images or page_boxes:
        for img in src[number].get_image_info():
            page.add_redact_annot(pymupdf.Rect(img["bbox"]), fill=(0, 0, 0))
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
