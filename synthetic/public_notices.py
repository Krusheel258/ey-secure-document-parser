"""Synthetic public notices: a gazette notification (no personal data → PUBLIC → may go to the LLM raw) and a
newspaper title-verification notice (names a private seller + phone → CONFIDENTIAL → only tokens leave).
Real public circulars for the dataset are downloaded separately (never committed if they name private people)."""
from pathlib import Path

import pymupdf

GAZETTE = """THE GAZETTE OF INDIA
EXTRAORDINARY
PART II - Section 3 - Sub-section (ii)
PUBLISHED BY AUTHORITY
Ministry of Power
NOTIFICATION
New Delhi, the 5th March, 2025
S.O. 1021(E).- In exercise of the powers conferred by section 3 of the Electricity Act, 2003, the Central
Government hereby notifies the revised Tariff Policy for the supply of electricity to consumers, which shall
come into force on the date of its publication in the Official Gazette.
[F. No. 23/2/2024-R&R]
Joint Secretary to the Government of India"""

TITLE_NOTICE = """PUBLIC NOTICE
Notice is hereby given that my client intends to purchase the property described below from Sri Mahesh Rao,
S/o Sri Govind Rao, residing at No. 22, Temple Street, Malleshwaram, Bengaluru - 560003, who claims to be the
absolute owner under a sale deed. Any person having any objection or claim shall contact the undersigned
within 7 days. Schedule of Property: Survey No. 45/2. Phone 9876543210.
Date: 10-11-2026"""


def notice_pdf(text: str) -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_textbox(pymupdf.Rect(50, 50, 545, 800), text, fontsize=10)
    return doc.tobytes()


GENERATORS = {"gazette_notification.pdf": lambda: notice_pdf(GAZETTE),
              "title_verification_notice.pdf": lambda: notice_pdf(TITLE_NOTICE)}

if __name__ == "__main__":
    out = Path(__file__).parent / "samples"
    for name, make in GENERATORS.items():
        (out / name).write_bytes(make())
        print("wrote", out / name)
