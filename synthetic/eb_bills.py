"""Synthetic EB bills as digital PDFs. Every person, number and address here is made up (brief §3).
Each board gets its own layout, labels and date format, like real bills.

Run `uv run python -m synthetic.eb_bills` to write the PDFs to synthetic/out/."""

import random
from pathlib import Path

import pymupdf

# One fake customer per bill; numbers are chosen so the bill's own arithmetic holds.
BESCOM_BILL = {
    "name": "Priya Sharma", "address": "12 3rd Cross, Jayanagar 4th Block, Bengaluru 560011",
    "account_id": "7712345678", "tariff": "LT-2a", "bill_date": "16-11-2026", "due_date": "30-11-2026",
    "period": ("15-10-2026", "14-11-2026"), "previous": 4521, "current": 4789,
    "fixed": "220.00", "energy": "1756.00", "tax": "177.84", "total": "2153.84",
}
TANGEDCO_BILL = {
    "name": "Anil Kumar", "address": "45 Gandhi Street, T Nagar, Chennai 600017",
    "sc_no": "04-512-334-781", "tariff": "LA1A", "bill_date": "05/11/2026", "due_date": "25/11/2026",
    "period": ("01/09/2026", "31/10/2026"), "previous": 10230, "current": 10642,  # TN bills every two months
    "fixed": "120.00", "energy": "1335.50", "tax": "0.00", "total": "1455.50",
}

MSEDCL_BILL = {
    "name": "Sneha Patil", "address": "Flat 7, Shanti Niwas, Kothrud, Pune 411038",
    "consumer_no": "170012345678", "tariff": "LT-I Res 1-Phase", "bill_date": "18-Nov-2026", "due_date": "08-Dec-2026",
    "period": ("17-Oct-2026", "16-Nov-2026"), "previous": 8120, "current": 8305,
    "fixed": "128.00", "energy": "1424.50", "tax": "248.40", "total": "1800.90",
}

# Grid layout copied from a modern "know your bill" page: labels over values, meter table, itemised charges.
# Charges: 1512.40 + 100 + 72.60 (duty) + 45 + 38.70 + 12 - 20 + 0 = 1760.70
TSSPDCL_BILL = {
    "name": "Ravi Teja Reddy", "address": "Plot 22, Road No. 5, Banjara Hills, Hyderabad 500034",
    "service_no": "110-245-367", "tariff": "LT-I(B) Domestic", "bill_date": "05-12-2026", "due_date": "20-12-2026",
    "period": ("04-11-2026", "03-12-2026"), "previous": 10178, "current": 10456,
    "energy": "1,512.40", "fixed": "100.00", "duty": "72.60", "total": "1,760.70",
    "other": [("Customer Charges", "45.00"), ("Fuel Adjustment Charge (FAC)", "38.70"),
              ("Delayed Payment Surcharge", "12.00"), ("Prompt Payment Rebate", "20.00"),
              ("Previous Outstanding", "0.00")],
}


def _pdf(lines: list[tuple[float, float, str]]) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    for x, y, text in lines:
        page.insert_text((x, y), text, fontsize=10)
    return doc.tobytes()


def bescom_pdf(b: dict = BESCOM_BILL) -> bytes:
    """BESCOM style: 'Label: value' on one line, dd-mm-yyyy dates."""
    rows = [
        "Bangalore Electricity Supply Company Limited (BESCOM)",
        "ELECTRICITY BILL",
        f"Account ID: {b['account_id']}",
        f"Name: {b['name']}",
        f"Address: {b['address']}",
        f"Tariff: {b['tariff']}",
        f"Bill Date: {b['bill_date']}",
        f"Billing Period: {b['period'][0]} to {b['period'][1]}",
        f"Due Date: {b['due_date']}",
        f"Previous Reading: {b['previous']}",
        f"Present Reading: {b['current']}",
        f"Units Consumed (Net Consumption): {b['current'] - b['previous']}",
        f"Fixed Charges: Rs. {b['fixed']}",
        f"Energy Charges: Rs. {b['energy']}",
        f"Tax: Rs. {b['tax']}",
        f"Net Amount Payable: Rs. {b['total']}",
    ]
    return _pdf([(50, 60 + 20 * i, row) for i, row in enumerate(rows)])


def tangedco_pdf(b: dict = TANGEDCO_BILL) -> bytes:
    """TANGEDCO style: a two-column table, label left and value right (the text comes out on separate lines),
    dd/mm/yyyy dates, a 'from - to' period."""
    rows = [
        ("Service Connection Number", b["sc_no"]),
        ("Consumer Name", b["name"]),
        ("Address", b["address"]),
        ("Tariff", b["tariff"]),
        ("Assessment Date", b["bill_date"]),
        ("Bill Period", f"{b['period'][0]} - {b['period'][1]}"),
        ("Last Date for Payment", b["due_date"]),
        ("Previous Reading", str(b["previous"])),
        ("Current Reading", str(b["current"])),
        ("Units Consumed", str(b["current"] - b["previous"])),
        ("Fixed Charges", b["fixed"]),
        ("Energy Charges", b["energy"]),
        ("Electricity Tax", b["tax"]),
        ("Net Amount", b["total"]),
    ]
    lines = [(50, 50, "Tamil Nadu Power Distribution Corporation Ltd (TNPDCL / TANGEDCO)"),
             (50, 70, "LT CURRENT CONSUMPTION BILL")]
    for i, (label, value) in enumerate(rows):
        lines += [(50, 100 + 20 * i, label), (300, 100 + 20 * i, value)]
    return _pdf(lines)


def msedcl_pdf(b: dict = MSEDCL_BILL) -> bytes:
    """MSEDCL style: 'Label : value', dd-Mon-yyyy dates, 'To' in the period."""
    rows = [
        "Maharashtra State Electricity Distribution Co. Ltd. (MSEDCL)",
        f"Consumer No : {b['consumer_no']}",
        f"Consumer Name : {b['name']}",
        f"Address : {b['address']}",
        f"Tariff Category : {b['tariff']}",
        f"Bill Date : {b['bill_date']}",
        f"Billing Period : {b['period'][0]} To {b['period'][1]}",
        f"Due Date : {b['due_date']}",
        f"Current Reading : {b['current']}",
        f"Previous Reading : {b['previous']}",
        f"Units Consumed : {b['current'] - b['previous']}",
        f"Fixed Charges : {b['fixed']}",
        f"Energy Charges : {b['energy']}",
        f"Electricity Duty : {b['tax']}",
        f"Net Bill Amount : {b['total']}",
    ]
    return _pdf([(50, 60 + 20 * i, row) for i, row in enumerate(rows)])


def tsspdcl_pdf(b: dict = TSSPDCL_BILL) -> bytes:
    """Grid layout: each label sits above its value in the same column; charges are a two-column table."""
    cols = (40, 190, 330, 460)

    def grid(y: int, labels: list[str], values: list[str]) -> list:
        return [(x, y, lab) for x, lab in zip(cols, labels)] + [(x, y + 13, val) for x, val in zip(cols, values)]

    units = str(b["current"] - b["previous"])
    lines = [(40, 40, "Telangana State Southern Power Distribution Company Limited (TSSPDCL)"),
             (40, 54, "BILL OF SUPPLY - LT DOMESTIC"),
             (330, 54, f"Amount Payable Rs. {b['total']}")]
    lines += grid(85, ["CONSUMER NAME", "SERVICE NO.", "TARIFF", "BILL NO."],
                  [b["name"], b["service_no"], b["tariff"], "BN2612-0457"])
    lines += [(40, 120, "SERVICE ADDRESS"), (40, 133, b["address"])]
    lines += grid(160, ["BILL DATE", "DUE DATE", "BILL PERIOD", "UNITS CONSUMED"],
                  [b["bill_date"], b["due_date"], f"{b['period'][0]} to {b['period'][1]}", units])
    lines += [(40, 200, "METER DETAILS")]
    lines += grid(215, ["METER NUMBER", "PRESENT READING", "PREVIOUS READING", "MULTIPLYING FACTOR"],
                  ["TS4471029", str(b["current"]), str(b["previous"]), "1"])
    rows = [("Energy Charges", b["energy"]), ("Fixed Charges", b["fixed"]), *b["other"][:2],
            ("Electricity Duty", b["duty"]), *b["other"][2:], ("NET AMOUNT PAYABLE", b["total"])]
    lines += [(40, 255, "BILL DETAILS")]
    for i, (label, amount) in enumerate(rows):
        lines += [(40, 272 + 14 * i, label), (400, 272 + 14 * i, f"Rs. {amount}")]
    return _pdf(lines)


def scanned(pdf: bytes, dpi: int = 200, skew: float = 0.0, specks: int = 0, seed: int = 7) -> bytes:
    """A bill as a scanner gives it: one image per page, no text layer. skew (degrees) and specks (dust dots)
    make it noisy; a low dpi blurs small digits. Same idea as printing, then scanning, a digital bill."""
    rng = random.Random(seed)  # the same "noise" every run, so tests are stable
    src = pymupdf.open(stream=pdf, filetype="pdf")
    out = pymupdf.open()
    for page in src:
        tilted = pymupdf.open()
        canvas = tilted.new_page(width=page.rect.width, height=page.rect.height)
        canvas.show_pdf_page(canvas.rect, src, page.number, rotate=skew)
        for _ in range(specks):
            canvas.draw_circle((rng.uniform(0, page.rect.width), rng.uniform(0, page.rect.height)),
                               rng.uniform(0.3, 1.2), color=(0.3, 0.3, 0.3), fill=(0.3, 0.3, 0.3))
        pix = canvas.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
        out.new_page(width=page.rect.width, height=page.rect.height).insert_image(page.rect, pixmap=pix)
    return out.tobytes(deflate=True)


def photo_png(pdf: bytes, dpi: int = 200) -> bytes:
    """The first page as a PNG, like a phone photo of the bill sent as an image."""
    return pymupdf.open(stream=pdf, filetype="pdf")[0].get_pixmap(dpi=dpi).tobytes("png")


GENERATORS = {"bescom_bill.pdf": bescom_pdf, "tangedco_bill.pdf": tangedco_pdf, "msedcl_bill.pdf": msedcl_pdf,
              "tsspdcl_grid_bill.pdf": tsspdcl_pdf,
              "bescom_scanned.pdf": lambda: scanned(bescom_pdf()),
              "tangedco_noisy_scan.pdf": lambda: scanned(tangedco_pdf(), dpi=150, skew=1.5, specks=150),
              "tsspdcl_photo.png": lambda: photo_png(tsspdcl_pdf())}

if __name__ == "__main__":
    out = Path(__file__).parent / "samples"
    out.mkdir(exist_ok=True)
    for name, make in GENERATORS.items():
        (out / name).write_bytes(make())
        print("wrote", out / name)
