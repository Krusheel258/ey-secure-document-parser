"""The document itself comes out redacted: text truly removed from digital PDFs, pixels blanked on scans."""

import pymupdf

from app.processing import pipeline
from app.processing.privacy import document_redaction, pii
from app.processing.reading import ocr, reader
from synthetic.eb_bills import BESCOM_BILL, bescom_pdf, scanned

NAME, ACCOUNT = BESCOM_BILL["name"], BESCOM_BILL["account_id"]


def run(pdf: bytes):
    pages, method = reader.read(pdf)
    tokens = pii.Tokens()
    result, _ = pipeline.process_text([reader.text_of(p) for p in pages], method, tokens)
    return result, document_redaction.redact(pdf, pages, tokens.hidden)


def text_of(pdf: bytes) -> str:
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        return "".join(page.get_text() for page in doc)


def test_full_text_is_redacted_not_only_the_fields():
    result, _ = run(bescom_pdf())
    text = "\n".join(result["redacted_text"])
    assert NAME not in text and ACCOUNT not in text
    # the same token as the field: "<PERSON_1>" reads consistently
    assert result["extracted_fields"]["consumer_name"] in text


def test_digital_pdf_text_is_removed_not_just_covered():
    _, (redacted, step) = run(bescom_pdf())
    text = text_of(redacted)  # what copy-paste or a PDF parser would still get out of the file
    assert step["produced"] and step["methods"] == ["pdf_redaction"]
    assert NAME not in text and ACCOUNT not in text and "Jayanagar" not in text
    assert "<PERSON_1>" in text and "BESCOM" in text  # tokens written in; the rest of the bill untouched


def test_scanned_bill_has_no_pii_left_even_for_ocr():
    _, (redacted, step) = run(scanned(bescom_pdf()))
    assert step["methods"] == ["flattened_image"]
    with pymupdf.open(stream=redacted, filetype="pdf") as doc:  # OCR the pixels again: an attacker's first try
        words, _ = ocr.ocr_words(doc[0])  # (read() would see the token labels as a text layer and skip OCR)
    text = " ".join(w[4] for w in words)
    assert "Priya" not in text and "Sharma" not in text and ACCOUNT not in text
    assert "BESCOM" in text


def test_value_not_found_on_the_page_gives_no_file():
    pdf = bescom_pdf()
    pages, _ = reader.read(pdf)
    redacted, step = document_redaction.redact(pdf, pages, {"Nowhere Person": "<PERSON_9>"})
    assert redacted is None and not step["produced"]
    assert "Nowhere" not in str(step)  # the trace never quotes the value


def test_aadhaar_is_masked_in_the_text_and_gone_from_the_pdf():
    aadhaar = "9999 4105 7058"  # UIDAI sandbox test number: passes Verhoeff, belongs to no real person
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), f"BESCOM ELECTRICITY BILL\nConsumer Aadhaar No: {aadhaar}\nName: Priya Sharma\n"
                                         "Consumer No.: 1234567890\nAddress: No. 4, MG Road, Bengaluru - 560001\n"
                                         "Units Consumed: 120\nNet Amount Payable: Rs. 940.00")
    pdf = doc.tobytes()
    result, (redacted, _) = run(pdf)
    assert aadhaar not in "\n".join(result["redacted_text"])
    assert "7058" not in text_of(redacted) and "XXXX XXXX XXXX" in text_of(redacted)


def test_a_name_found_on_a_later_page_is_hidden_on_every_page(monkeypatch):
    def ner_sees_it_only_on_page_2(text, tokens):
        if text.startswith("Page 2"):
            tokens("PERSON", "Ramesh Gowda")
            return text.replace("Ramesh Gowda", "<PERSON_1>"), {}
        return text, {}

    monkeypatch.setattr(pii, "redact_text", ner_sees_it_only_on_page_2)
    pages, _ = pii.redact_pages(["Page 1 ref: Ramesh Gowda, Roundabout road", "Page 2 Sri Ramesh Gowda"], pii.Tokens())
    assert pages[0] == "Page 1 ref: <PERSON_1>, Roundabout road"


def pipeline_redact(pdf: bytes):
    pdf = reader.to_pdf(pdf, ".pdf")
    return run(pdf)


def test_rotated_page_is_redacted_in_the_right_place():
    doc = pymupdf.open(stream=bescom_pdf(), filetype="pdf")
    doc[0].set_rotation(90)  # a page saved sideways: words and boxes use other coordinates than the pixels
    _, (redacted, step) = pipeline_redact(doc.tobytes())
    assert step["produced"] and NAME not in text_of(redacted) and "BESCOM" in text_of(redacted)


def test_metadata_annotations_and_links_are_scrubbed():
    doc = pymupdf.open(stream=bescom_pdf(), filetype="pdf")
    doc.set_metadata({"author": NAME, "title": f"Bill of {NAME}"})
    doc[0].add_text_annot((300, 300), f"call {NAME}")  # a sticky note holding the name
    doc[0].insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(0, 0, 50, 50), "uri": "https://x.test/priya"})
    _, (redacted, _) = run(doc.tobytes())
    with pymupdf.open(stream=redacted, filetype="pdf") as out:
        assert NAME not in str(out.metadata) and not list(out[0].annots()) and not out[0].get_links()


def test_verification_refuses_a_file_where_the_value_is_still_readable(monkeypatch):
    monkeypatch.setattr(document_redaction, "_locate", lambda *a: True)  # "found" it, but drew no box
    _, (redacted, step) = run(bescom_pdf())
    assert redacted is None and "verification" in step["reason"]


def test_searchable_scan_is_read_from_its_pixels_not_its_hidden_text():
    """A copier's searchable PDF: the scan image plus an invisible OCR layer that missed the name."""
    doc = pymupdf.open(stream=scanned(bescom_pdf()), filetype="pdf")
    doc[0].insert_text((72, 760), "copier OCR layer without the consumer name at all", render_mode=3)  # invisible
    result, (redacted, step) = run(doc.tobytes())
    assert step["methods"] == ["flattened_image"]  # treated as a scan
    assert result["extracted_fields"]["consumer_name"] == "<PERSON_1>"  # the name came from the pixels
    with pymupdf.open(stream=redacted, filetype="pdf") as out:
        assert "Priya" not in " ".join(w[4] for w in ocr.ocr_words(out[0], angle=0)[0])
