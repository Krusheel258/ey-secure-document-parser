"""Bounded DOCX paragraph extraction and PDF conversion using stdlib XML/ZIP."""

import io
import textwrap
import zipfile
from xml.etree import ElementTree

import pymupdf

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_XML_BYTES = 20 * 1024 * 1024  # a zip bomb inflates far past this; real documents stay well under
LINES_PER_PAGE = 50
LINE_CHARS = 85  # fits the page width at 9 pt, so the text box never wraps a line by itself


class BadDocx(ValueError):
    """Raised when a DOCX archive is corrupt or exceeds safe XML size limits."""


def paragraphs(content: bytes) -> list[str]:
    """Extract paragraph strings in reading order from ``word/document.xml``."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > MAX_XML_BYTES:
                raise BadDocx("document.xml too large")
            # Bounded stream read defends against lying central-directory file_size headers (zip bombs).
            with z.open(info) as stream:
                xml_bytes = stream.read(MAX_XML_BYTES + 1)
            if len(xml_bytes) > MAX_XML_BYTES:
                raise BadDocx("document.xml too large")
            root = ElementTree.fromstring(xml_bytes)
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as e:
        raise BadDocx(type(e).__name__) from None
    out = []
    for p in root.iter(f"{W}p"):
        text = "".join(t.text or "" for t in p.iter(f"{W}t"))
        out.append(text)
    return out


def to_pdf(content: bytes) -> bytes:
    """Render extracted DOCX paragraphs into an A4 multi-page PDF."""
    lines = [line for p in paragraphs(content) for line in textwrap.wrap(p, LINE_CHARS) or [""]]
    doc = pymupdf.open()
    for i in range(0, max(len(lines), 1), LINES_PER_PAGE):
        page = doc.new_page()
        left = page.insert_textbox(pymupdf.Rect(50, 50, 545, 800), "\n".join(lines[i:i + LINES_PER_PAGE]), fontsize=9)
        if left < 0:  # PyMuPDF writes nothing at all when the text does not fit: fail instead of losing the page
            raise BadDocx("text does not fit the page")
    return doc.tobytes()
