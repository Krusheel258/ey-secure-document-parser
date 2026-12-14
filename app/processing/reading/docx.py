"""DOCX → text with the standard library: a .docx is a zip holding word/document.xml; paragraphs are <w:p>, text
runs <w:t>, table cells <w:tc>. Then the text is laid out as PDF pages, so a Word file takes the same path as a
digital PDF (classify → extract → redact text → redacted PDF copy). No python-docx for ~20 lines."""
import io
import zipfile
from xml.etree import ElementTree

import pymupdf

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_XML_BYTES = 20 * 1024 * 1024  # a zip bomb inflates far past this; real documents stay well under
LINES_PER_PAGE = 60


class BadDocx(ValueError):
    pass


def paragraphs(content: bytes) -> list[str]:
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
    for p in root.iter(f"{W}p"):  # table cells hold paragraphs too, so they come out in reading order
        text = "".join(t.text or "" for t in p.iter(f"{W}t"))
        out.append(text)
    return out


def to_pdf(content: bytes) -> bytes:
    lines = paragraphs(content)
    doc = pymupdf.open()
    for i in range(0, max(len(lines), 1), LINES_PER_PAGE):
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(50, 50, 545, 800), "\n".join(lines[i:i + LINES_PER_PAGE]), fontsize=9)
    return doc.tobytes()
