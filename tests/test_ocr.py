"""Scans and photos go through Tesseract (about 0.5 s a page), then the same value-first extraction."""

from app.processing import pipeline
from app.processing.reading import reader
from synthetic.eb_bills import bescom_pdf, photo_png, scanned, tangedco_pdf, tsspdcl_pdf


def missing(result):
    return [k for k, v in result["extracted_fields"].items() if v is None]


def test_clean_scan_is_read_like_the_digital_bill():
    pages, method = reader.extract(scanned(bescom_pdf()))
    result, originals = pipeline.process_text(pages, method)
    assert method == "ocr" and result["processing_trace"][0]["method"] == "ocr"
    assert missing(result) == [] and result["validation_errors"] == []
    assert result["extracted_fields"]["total_amount"] == "2153.84" and "Priya Sharma" in originals.values()


def test_phone_photo_png_with_grid_layout_and_charges():
    result, _ = pipeline.process_text(*reader.extract(photo_png(tsspdcl_pdf()), ".png"))
    assert missing(result) == [] and result["validation_errors"] == []
    assert len(result["extracted_fields"]["other_charges"]) == 5


def test_noisy_tilted_scan_still_gets_most_fields():
    for skew in (1.5, -2.0):  # tilt both ways; specks; 150 dpi
        result, _ = pipeline.process_text(*reader.extract(scanned(tangedco_pdf(), dpi=150, skew=skew, specks=150)))
        assert len(missing(result)) <= 2 and result["validation_errors"] == []
        assert not missing(result) or "not found" in " ".join(result["warnings"])  # a loss is reported, never invented


def test_a_huge_photo_is_ocrd_at_a_capped_size():
    import time

    import pymupdf
    pix = pymupdf.open(stream=bescom_pdf(), filetype="pdf")[0].get_pixmap(dpi=500)
    pix.set_dpi(72, 72)  # phone photos carry no real DPI: the page becomes one point per pixel, ~4100 x 5800 pt
    photo = pix.tobytes("png")
    assert max(pymupdf.open(stream=photo, filetype="png")[0].rect) > 4000
    start = time.perf_counter()
    result, _ = pipeline.process_text(*reader.extract(photo, ".png"))
    assert time.perf_counter() - start < 10 and result["extracted_fields"]["total_amount"] == "2153.84"
