"""Scans and photos go through Tesseract (about 0.5 s a page), then the same value-first extraction."""

from app.processing.stages import eb_bill, pdf_text
from synthetic.eb_bills import bescom_pdf, photo_png, scanned, tangedco_pdf, tsspdcl_pdf


def missing(result):
    return [k for k, v in result["fields"].items() if v is None]


def test_clean_scan_is_read_like_the_digital_bill():
    pages, method = pdf_text.extract(scanned(bescom_pdf()))
    result, originals = eb_bill.process(pages, method)
    assert method == "ocr" and result["processing_trace"][0]["method"] == "ocr"
    assert missing(result) == [] and result["validation_errors"] == []
    assert result["fields"]["total_amount"] == "2153.84" and "Priya Sharma" in originals.values()


def test_phone_photo_png_with_grid_layout_and_charges():
    result, _ = eb_bill.process(*pdf_text.extract(photo_png(tsspdcl_pdf()), ".png"))
    assert missing(result) == [] and result["validation_errors"] == []
    assert len(result["fields"]["other_charges"]) == 5


def test_noisy_tilted_scan_still_gets_most_fields():
    for skew in (1.5, -2.0):  # tilt both ways; specks; 150 dpi
        result, _ = eb_bill.process(*pdf_text.extract(scanned(tangedco_pdf(), dpi=150, skew=skew, specks=150)))
        assert len(missing(result)) <= 2 and result["validation_errors"] == []
        assert "not found" in " ".join(result["warnings"])  # what OCR lost is reported, never invented
