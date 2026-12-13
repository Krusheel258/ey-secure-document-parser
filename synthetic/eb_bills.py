"""Synthetic EB bills as digital PDFs. Every person, number and address here is made up (REQUIREMENTS §3).
Each board gets its own layout, labels and date format, like real bills.

Run `uv run python -m synthetic.eb_bills` to write the PDFs to synthetic/out/."""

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


GENERATORS = {"bescom_bill.pdf": bescom_pdf, "tangedco_bill.pdf": tangedco_pdf, "msedcl_bill.pdf": msedcl_pdf}

if __name__ == "__main__":
    out = Path(__file__).parent / "samples"
    out.mkdir(exist_ok=True)
    for name, make in GENERATORS.items():
        (out / name).write_bytes(make())
        print("wrote", out / name)
