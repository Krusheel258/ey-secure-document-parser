"""Synthetic sale deeds (fake people, invalid-checksum Aadhaars, PAN-format strings): Tamil Nadu and Karnataka
flavours, 3 pages each, structure from take-home/ey-sale-deed-research.md (e-stamp → parties → consideration →
schedule + boundaries → witnesses → SRO endorsement). Karnataka has two sellers (multi-party).
Run `uv run python -m synthetic.sale_deeds` to write the PDFs into synthetic/samples/."""
import io
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import pymupdf

from app.processing.extraction.amounts import number_to_words
from synthetic.eb_bills import scanned

TN_DEED = {
    "title": "SALE DEED", "place": "Chennai", "date": "12-03-2024", "estamp": "IN-TN43219876543210X",
    "sellers": [("Thiru", "Ramesh Kumar", "S/o", "Thiru Venkatesan", 52, "ABCPK1234F", "4991 1866 5247",
                 "No. 14, Gandhi Street, Tambaram, Chennai - 600045")],
    "seller_role": "VENDOR",
    "buyers": [("Tmt", "Lakshmi Devi", "W/o", "Thiru Suresh Babu", 38, "BXZPL5678K", "2345 6789 0125",
                "No. 7, Lake View Road, Velachery, Chennai - 600042")],
    "buyer_role": "PURCHASER",
    "amount": 45_00_000, "amount_text": "45,00,000",
    "survey": "123/4B", "plot": "17", "extent": "2400 Sq. Ft.",
    "village": "Tambaram", "taluk": "Tambaram", "district": "Chengalpattu",
    "boundaries": {"North": "Land of Thiru Murugan Pillai", "South": "20 Feet Road",
                   "East": "Plot No. 18", "West": "Plot No. 16"},
    "stamp_duty": "3,15,000", "registration_fee": "45,000",
    "doc_no": "4521/2024", "sro": "Tambaram", "reg_date": "12-03-2024",
    "witnesses": ["Thiru Senthil Nathan", "Selvi Kavitha Raman"],
}

KA_DEED = {
    "title": "DEED OF ABSOLUTE SALE (KRAYA PATRA)", "place": "Bengaluru", "date": "05-08-2025",
    "estamp": "IN-KA98765432101234Y",
    "sellers": [("Sri", "Manjunath Gowda", "S/o", "Sri Ramegowda", 60, "AMQPG4321H", "5432 1098 7654", None),
                ("Smt", "Savitha Gowda", "W/o", "Sri Manjunath Gowda", 55, "BKRPS8765J", "6789 0123 4567",
                 "#45, 2nd Main Road, Vijayanagar, Bengaluru - 560040")],
    "seller_role": "SELLERS",
    "buyers": [("Sri", "Arjun Rao", "S/o", "Sri Prakash Rao", 34, "CDEPR2468M", "3456 7890 1235",
                "Flat 302, Green Residency, Whitefield, Bengaluru - 560066")],
    "buyer_role": "PURCHASER",
    "amount": 1_25_50_000, "amount_text": "1,25,50,000",
    "survey": "56/2", "plot": "9", "extent": "1 Acre 20 Guntas",
    "village": "Hoskote", "taluk": "Hoskote", "district": "Bengaluru Rural",
    "boundaries": {"North": "Property of Sri Nagaraj", "South": "Village Road",
                   "East": "Sy. No. 57", "West": "Government Land"},
    "stamp_duty": "6,90,250", "registration_fee": "1,25,500",
    "doc_no": "2345/2025-26", "sro": "Hoskote", "reg_date": "05-08-2025",
    "witnesses": ["Sri Kiran Kumar", "Smt Rekha Shetty"],
}


def _party(p: tuple) -> str:
    hon, name, rel, rel_name, age, pan, aadhaar, address = p
    text = f"{hon} {name}, {rel} {rel_name}, aged about {age} years, PAN: {pan}, Aadhaar No: {aadhaar}"
    return text + (f", residing at {address}" if address else "")


def _side(parties: list[tuple], role: str) -> str:
    joined = " and ".join(_party(p) for p in parties)
    return joined + f", hereinafter {'jointly ' if len(parties) > 1 else ''}called the {role}"


def deed_pages(d: dict) -> list[str]:
    words = number_to_words(d["amount"])
    b = d["boundaries"]
    return [
        (f"e-Stamp Certificate No. {d['estamp']}\nStamp Duty Paid: Rs. {d['stamp_duty']}\n"
        f"Consideration Price: Rs. {d['amount_text']}\n\n{d['title']}\n\n"
        f"This Deed of Sale is executed at {d['place']} on {d['date']}\n\nBY AND BETWEEN\n\n"
        f"{_side(d['sellers'], d['seller_role'])} of the ONE PART;\n\nAND\n\n"
        f"{_side(d['buyers'], d['buyer_role'])} of the OTHER PART."),

        (f"NOW THIS DEED WITNESSETH AS FOLLOWS:\n\nIn consideration of a sum of Rs. {d['amount_text']}/- "
        f"(Rupees {words} only) paid by the {d['buyer_role']} to the {d['seller_role']}, the receipt of which is "
        f"acknowledged, the {d['seller_role']} hereby sells and conveys the property described in the Schedule "
        f"of Property below, with vacant possession.\n\nSCHEDULE OF PROPERTY\n\n"
        f"Survey No. {d['survey']}, Plot No. {d['plot']}, Extent: {d['extent']}\n"
        f"Village: {d['village']}, Taluk: {d['taluk']}, District: {d['district']}\n\n"
        f"BOUNDARIES:\nNorth by: {b['North']}\nSouth by: {b['South']}\nEast by: {b['East']}\nWest by: {b['West']}"),

        "IN WITNESS WHEREOF the parties have signed this deed on the day and year first above written.\n\n"
        "WITNESSES:\n" + "\n".join(f"{i}. {w}" for i, w in enumerate(d["witnesses"], 1)) +
        f"\n\nENDORSEMENT OF THE SUB-REGISTRAR\nDocument No. {d['doc_no']}, Book I\n"
        f"Registered at the Office of the Sub-Registrar, {d['sro']} on {d['reg_date']}\n"
        f"Stamp Duty: Rs. {d['stamp_duty']}\nRegistration Fee: Rs. {d['registration_fee']}\n"
        "[Photograph]   [Left Thumb Impression]   [Signature]",
    ]


def deed_pdf(d: dict = TN_DEED) -> bytes:
    doc = pymupdf.open()
    for text in deed_pages(d):
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(50, 50, 545, 800), text, fontsize=10)
    return doc.tobytes()


def deed_docx(d: dict = TN_DEED) -> bytes:
    """The same deed as a Word file: a zip with word/document.xml, one <w:p> per line (enough for any reader)."""
    paras = "".join(f'<w:p><w:r><w:t xml:space="preserve">{escape(line)}</w:t></w:r></w:p>'
                    for page in deed_pages(d) for line in page.split("\n"))
    xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w='
           '"http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' + paras + '</w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


GENERATORS = {"tn_sale_deed.pdf": lambda: deed_pdf(TN_DEED), "ka_sale_deed.pdf": lambda: deed_pdf(KA_DEED),
              "ka_sale_deed.docx": lambda: deed_docx(KA_DEED),
              "tn_sale_deed_scanned.pdf": lambda: scanned(deed_pdf(TN_DEED), skew=1.0, specks=60)}

if __name__ == "__main__":
    out = Path(__file__).parent / "samples"
    for name, make in GENERATORS.items():
        (out / name).write_bytes(make())
        print("wrote", out / name)
