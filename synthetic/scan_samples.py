"""Realistic scans and photos of the documents in ``samples/``: 10 scanned PDFs, 5 photos, 2 hard ones.

Each file is an existing sample printed and captured again, so its expected values stay the same.
Run ``uv run python -m synthetic.scan_samples``.
"""

import json
from pathlib import Path

import pymupdf

from synthetic.eb_bills import scanned

SAMPLES = Path(__file__).parent.parent / "samples"
OUT = SAMPLES.parent / "samples-scanned"


def photo(pdf: bytes, skew: float, dpi: int, quality: int) -> bytes:
    """First page as a grey JPEG from a phone: slightly tilted, compressed, dusty."""
    page = pymupdf.open(stream=scanned(pdf, dpi=dpi, skew=skew, specks=40), filetype="pdf")[0]
    return page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY).tobytes("jpeg", jpg_quality=quality)  # a low dpi enlarged to 200 = blur


def sideways(pdf: bytes) -> bytes:
    """A scan fed into the scanner sideways: the page image itself is turned, with no rotation flag."""
    src, out = pymupdf.open(stream=scanned(pdf, dpi=200), filetype="pdf"), pymupdf.open()
    for page in src:
        page.set_rotation(90)
        pix = page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
        new = out.new_page(width=page.rect.width, height=page.rect.height)
        new.insert_image(new.rect, pixmap=pix)
    return out.tobytes(deflate=True)


SCANS = {  # sample → (dpi, tilt in degrees, specks)
    "msedcl_specimen_style": (200, 0.6, 40),
    "aeml_grid_style": (200, -0.8, 40),
    "tn_sale_deed_realistic": (200, 0.5, 60),
    "ka_kraya_patra_realistic": (200, -1.0, 60),
    "ts_sale_deed_realistic": (150, 0.8, 60),
    "gazette_part2_notification": (200, 0.4, 30),
    "gazette_part4_change_of_name": (200, -0.5, 40),
    "municipal_tender_notice": (150, 0.7, 40),
    "rental_agreement_negative": (200, 1.0, 60),
    "property_tax_receipt_negative": (200, -0.6, 40),
}
PHOTOS = {  # sample → (tilt in degrees, dpi, JPEG quality)
    "bescom_print_style": (0.8, 200, 75),
    "tnpdcl_bimonthly_style": (-1.0, 170, 70),
    "lost_deed_newspaper_notice": (1.2, 200, 70),
    "newspaper_title_notice": (-0.7, 200, 75),
    "salary_slip_negative": (1.0, 170, 70),
}


def main() -> None:
    """Write every file and its expected values."""
    OUT.mkdir(exist_ok=True)
    known = json.loads((SAMPLES / "expected.json").read_text())
    files = {f"{n}_scan.pdf": (n, scanned(_pdf(n), dpi, tilt, specks)) for n, (dpi, tilt, specks) in SCANS.items()}
    files |= {f"{n}_photo.jpg": (n, photo(_pdf(n), tilt, dpi, quality)) for n, (tilt, dpi, quality) in PHOTOS.items()}
    files["bescom_blurry_photo.jpg"] = ("bescom_print_style", photo(_pdf("bescom_print_style"), 2.5, 90, 45))
    files["lost_deed_sideways_scan.pdf"] = ("lost_deed_newspaper_notice", sideways(_pdf("lost_deed_newspaper_notice")))
    for name, (_, content) in files.items():
        (OUT / name).write_bytes(content)
    expected = {name: known[f"{sample}.pdf"] for name, (sample, _) in files.items()}
    (OUT / "expected.json").write_text(json.dumps(expected, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {len(files)} files to {OUT}")


def _pdf(sample: str) -> bytes:
    return (SAMPLES / f"{sample}.pdf").read_bytes()


if __name__ == "__main__":
    main()
