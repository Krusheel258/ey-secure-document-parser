import pymupdf

from app.domain.document import Document
from app.processing import pipeline
from app.processing.extraction import amounts
from app.processing.extraction.sale_deed import extractor
from app.processing.privacy import pii
from synthetic.eb_bills import scanned
from synthetic.sale_deeds import KA_DEED, TN_DEED, deed_pages, deed_pdf

RAW = ["Ramesh", "Venkatesan", "Gandhi Street", "4991 1866", "Lakshmi", "Murugan", "Senthil", "Manjunath",
       "Savitha", "Vijayanagar", "5432 1098", "Arjun", "Whitefield", "123/4B", "AMQPG4321H", "ABCPK1234F"]


def run(pdf: bytes):
    result, originals, redacted = pipeline.run_pipeline(Document("x", ".pdf", "", 0), pdf)
    return result, originals, "".join(p.get_text() for p in pymupdf.open(stream=redacted, filetype="pdf"))


def test_two_states_three_pages_every_minimum_field():
    for deed, sellers in ((TN_DEED, 1), (KA_DEED, 2)):  # Karnataka: two sellers sharing one address
        result, originals, _ = run(deed_pdf(deed))
        f = result["extracted_fields"]
        assert (result["document_type"], result["sensitivity_level"]) == ("SALE_DEED", "RESTRICTED")
        assert len(f["sellers"]) == sellers and len(f["buyers"]) == 1 and len(f["witnesses"]) == 2
        assert f["document_number"] == deed["doc_no"] and f["sub_registrar_office"] == deed["sro"]
        assert int(float(f["sale_consideration"])) == deed["amount"] and result["validation_errors"] == []
        assert f["property_description"]["extent"].startswith(deed["extent"].rstrip("."))
        seller = f["sellers"][-1]
        assert seller["age"] == deed["sellers"][-1][4] and originals[seller["name"]] == deed["sellers"][-1][1]
        buyer = f["buyers"][0]
        assert originals[seller["address"]] == deed["sellers"][-1][7] and originals[buyer["address"]] == deed["buyers"][0][7]


def test_no_party_property_or_id_value_survives_in_text_or_file():
    for pdf in (deed_pdf(TN_DEED), deed_pdf(KA_DEED), scanned(deed_pdf(TN_DEED), skew=1.0, specks=60)):
        result, originals, file_text = run(pdf)
        text = "\n".join(result["redacted_text"])
        assert not [v for v in RAW if v in text or v in file_text]
        # Aadhaar never vaulted
        assert not [v for v in originals.values() if len(v.replace(" ", "")) == 12 and v.replace(" ", "").isdigit()]


def test_consideration_in_words_must_match_the_figures():
    text = ("In consideration of a sum of Rs. 12,34,567/- (Rupees Twelve Lakh Thirty-Four Thousand only) paid by "
            "the PURCHASER")
    part, _ = extractor.extract(text, pii.Tokens())
    assert part["validation_errors"] == ["sale_consideration 1234567 ≠ amount in words (1234000)"]


def test_indian_amounts_round_trip():
    for n in (1, 45_00_000, 1_25_50_000, 99_99_99_999):
        assert amounts.words_to_number(amounts.number_to_words(n)) == n
    assert str(amounts.figures("₹12,34,567.00")) == "1234567.00"


def test_a_word_file_takes_the_same_path_and_gets_a_redacted_pdf():
    from synthetic.sale_deeds import deed_docx
    result, _originals, redacted = pipeline.run_pipeline(Document("x", ".docx", "", 0), deed_docx(KA_DEED))
    file_text = "".join(p.get_text() for p in pymupdf.open(stream=redacted, filetype="pdf"))
    assert (result["document_type"], len(result["extracted_fields"]["sellers"])) == ("SALE_DEED", 2)
    assert not [v for v in RAW if v in file_text or v in "\n".join(result["redacted_text"])]


def test_a_broken_word_file_fails_cleanly():
    import pytest

    from app.processing.reading.docx import BadDocx
    with pytest.raises(BadDocx):
        pipeline.run_pipeline(Document("x", ".docx", "", 0), b"PK\x03\x04 not really a zip")


def test_redaction_follows_the_config_per_type_and_level(monkeypatch):
    # shipped config: a RESTRICTED deed's PAN is masked, not tokenized, so the vault keeps no copy
    result, originals = pipeline.process_text(deed_pages(TN_DEED))
    assert result["sensitivity_level"] == "RESTRICTED"
    assert not [t for t in originals if t.startswith("<IN_PAN")] and "XXXXXXXXXX" in "\n".join(result["redacted_text"])
    # per type: names removed instead of tokenized
    monkeypatch.setitem(pii.redaction().by_entity, "PERSON", "remove")
    result, originals = pipeline.process_text(deed_pages(TN_DEED))
    assert pii.REMOVED in "\n".join(result["redacted_text"]) and not [t for t in originals if "PERSON" in t]
