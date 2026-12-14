"""More test documents for samples/: deeds (scanned, DOCX, joint buyers), notices (lost deed, tender), structured
files (XLSX, nested JSON, CSV with and without personal data) and out-of-scope negatives. All people, numbers and
addresses are invented; every Aadhaar fails the Verhoeff checksum (asserted below), PANs only have the PAN shape.
Run `uv run python -m synthetic.more_samples` to (re)write the files into samples/."""
import csv
import io
import json
from pathlib import Path

import openpyxl
from presidio_analyzer.predefined_recognizers import InAadhaarRecognizer

from synthetic.eb_bills import scanned
from synthetic.public_notices import notice_pdf
from synthetic.sale_deeds import deed_docx, deed_pdf

AP_DEED = {
    "title": "SALE DEED", "place": "Visakhapatnam", "date": "18-11-2026", "estamp": "IN-AP56473829104857Z",
    "sellers": [("Sri", "Bonthu Venkata Ramana", "S/o", "Sri Bonthu Appa Rao", 63, "AKLPR7731Q", "7310 4429 8812",
                 "D.No. 9-14-21, Siripuram, Visakhapatnam - 530003")],
    "seller_role": "VENDOR",
    "buyers": [("Sri", "Gudivada Kiran Kumar", "S/o", "Sri Gudivada Satyam", 41, "BQRPK2290L", "6620 1934 5571",
                "Flat 4B, Sai Towers, MVP Colony, Visakhapatnam - 530017"),
               ("Smt", "Gudivada Swathi", "W/o", "Sri Gudivada Kiran Kumar", 37, "CWEPS6612N", "5518 7720 3394",
                "Flat 4B, Sai Towers, MVP Colony, Visakhapatnam - 530017")],
    "buyer_role": "VENDEES",
    "amount": 52_75_000, "amount_text": "52,75,000",
    "survey": "88/3", "plot": "41", "extent": "240 Sq. Yards",
    "village": "Madhurawada", "taluk": "Visakhapatnam Rural", "district": "Visakhapatnam",
    "boundaries": {"North": "40 Feet Road", "South": "Plot No. 52", "East": "Plot No. 42", "West": "Plot No. 40"},
    "stamp_duty": "3,95,625", "registration_fee": "52,750",
    "doc_no": "11842/2026", "sro": "Madhurawada", "reg_date": "18-11-2026",
    "witnesses": ["Sri Pydi Raju", "Sri Allu Naveen"],
}

MH_DEED = {
    "title": "SALE DEED", "place": "Pune", "date": "02-12-2026", "estamp": "IN-MH77120934561278P",
    "sellers": [("Shri", "Dattatray Ganpat Kulkarni", "S/o", "Shri Ganpat Kulkarni", 66, "AHFPK4410D",
                 "8803 2291 4467", "Flat 7, Shantiban Society, Kothrud, Pune - 411038")],
    "seller_role": "VENDOR",
    "buyers": [("Smt", "Neha Sameer Joshi", "W/o", "Shri Sameer Joshi", 33, "BZTPJ9081C", "4417 6603 2289",
                "B-204, Lunkad Gardens, Viman Nagar, Pune - 411014")],
    "buyer_role": "PURCHASER",
    "amount": 86_40_000, "amount_text": "86,40,000",
    "survey": "214/1A", "plot": "B-11", "extent": "960 Sq. Ft.",
    "village": "Kothrud", "taluk": "Haveli", "district": "Pune",
    "boundaries": {"North": "Internal Road", "South": "Plot No. B-12", "East": "Open Space", "West": "Plot No. B-10"},
    "stamp_duty": "6,04,800", "registration_fee": "30,000",
    "doc_no": "18765/2026", "sro": "Haveli No. 2", "reg_date": "02-12-2026",
    "witnesses": ["Shri Amol Pawar", "Shri Rahul Deshmukh"],
}

LOST_DEED_NOTICE = """PUBLIC NOTICE
Notice is hereby given to the public at large that my client Smt. Kavitha Narayanan, W/o Sri R. Narayanan,
residing at No. 31, 4th Cross, Indiranagar, Bengaluru - 560038, has lost the original registered Sale Deed
bearing Document No. 6634/2009-10, registered at the office of the Sub-Registrar, Shivajinagar, relating to the
property bearing Survey No. 77/4, while travelling on 21-11-2026. A complaint has been lodged with the police.
Any person who finds the said document or has any claim over the property shall contact the undersigned within
15 days, failing which no claim shall be entertained.
S. Raghavendra, Advocate, No. 9, Cubbon Road, Bengaluru. Ph: 9845012345
Date: 08-12-2026"""

TENDER_NOTICE = """PUNE MUNICIPAL CORPORATION
Road Department
E-TENDER NOTICE
NIT No. PMC/RD/2026-27/118                                              Date: 01-12-2026
Online tenders are invited from registered contractors for resurfacing of internal roads in Ward No. 12
(Kothrud), Estimated cost Rs. 1,84,50,000. Tender fee Rs. 5,000 plus GST; EMD Rs. 1,84,500.
Last date for online submission: 22-12-2026 up to 15:00 hrs. Bids will be opened on 24-12-2026 at 11:00 hrs.
Tender documents are available on the e-procurement portal. The Corporation reserves the right to reject
any or all tenders without assigning any reason.
Executive Engineer, Road Department"""

PROPERTY_TAX_RECEIPT = """GREATER CHENNAI CORPORATION
PROPERTY TAX RECEIPT
Receipt No: PT/09/2026/448127                 Date: 29-09-2026
Zone: 09   Division: 118   Bill No: 01452   Sub No: 000
Name of Owner: Thiru A. Selvaraj
Property Address: No. 18, Bharathi Street, Nungambakkam, Chennai - 600034
Half Year: 2026-27 / I (April - September)
Property Tax: Rs. 2,846.00   Education Cess: Rs. 142.00   Library Cess: Rs. 28.00
Total Paid: Rs. 3,016.00   Mode: Online (UPI)
This is a computer generated receipt."""

SALARY_SLIP = """SRI LAKSHMI TEXTILES PVT LTD
PAYSLIP FOR THE MONTH OF NOVEMBER 2026
Employee Name: Pooja Hegde Rao        Employee ID: SLT-0412
Designation: Accounts Executive       PAN: DFRPR5521K
Bank A/c No: 50100277341892          UAN: 101722349981
Basic: 24,000.00   HRA: 9,600.00   Special Allowance: 6,400.00
PF: 2,880.00   Professional Tax: 200.00
Net Pay: 36,920.00"""

# two label/value columns per line, like HR-system payslips: NER misses a name sandwiched between columns
PAYSLIP_TABLE = """                    Meridian Softworks Private Limited
                    Pay Slip for the Month of October 2026
EMPCODE         20031477                 UAN NO          100938475612
EMPNAME         Nikhil Raghavendra Bhat  STD DAYS        31.00
DESIGNATION     Senior Engineer          WRKDAYS         31.00
DOJ             11/03/2022               LOP DAYS        0.00
PAN             BHKPB4471M               BANK NAME       Axis Bank
DEPARTMENT      Platform                 ACCOUNT NO      918010044127365
LOCATION        Pune                     IFSC CODE       UTIB0000123
Basic Pay       62,000.00                Provident fund  7,440.00
GROSS EARNINGS  1,48,600.00              GROSS DEDUCTION 29,315.00
NET PAY : 1,19,285.00"""


def _mono_pdf(text: str) -> bytes:
    import pymupdf
    doc = pymupdf.open()
    doc.new_page().insert_text((40, 60), text, fontname="cour", fontsize=8.5)
    return doc.tobytes()


KYC_ROWS = [
    ("customer_name", "mobile", "email", "pan", "aadhaar_no", "city", "risk_category"),
    ("Arvind Menon", "9447012345", "arvind.menon@example.com", "AQWPM4471K", "3321 7765 0918", "Kochi", "LOW"),
    ("Farah Siddiqui", "9820098765", "farah.s@example.com", "BNMPS2208R", "9104 5526 7731", "Mumbai", "MEDIUM"),
    ("Harpreet Singh Gill", "9814023456", "hp.gill@example.com", "CXZPG7719T", "2207 9183 4465", "Ludhiana", "LOW"),
]

LOANS = {"branch": "Kothrud", "generated_on": "2026-12-01", "accounts": [
    {"loan_account": "HL00918273", "borrower": {"name": "Sameer Joshi", "mobile": "9922334455",
     "address": "B-204, Lunkad Gardens, Viman Nagar, Pune - 411014"}, "sanctioned": 4500000, "emi": 39870},
    {"loan_account": "HL00918274", "borrower": {"name": "Ritu Agarwal", "mobile": "9890011223",
     "address": "12, Prabhat Road, Erandwane, Pune - 411004"}, "sanctioned": 2800000, "emi": 24810},
]}

PAYROLL_ROWS = [
    ("emp_id", "employee_name", "department", "bank_account", "ifsc", "net_salary"),
    ("E-1021", "Vivek Chandran", "Finance", "602010045512", "HDFC0001234", "54200"),
    ("E-1022", "Meenakshi Iyer", "HR", "917010056677123", "UTIB0000456", "61850"),
    ("E-1023", "Tarun Bhattacharya", "IT", "38291045567", "SBIN0007788", "72400"),
]

BRANCH_ROWS = [  # no personal data: a branch list (cities, IFSC, PIN codes)
    ("branch_code", "branch_name", "city", "state", "ifsc", "pincode"),
    ("KA-014", "Jayanagar", "Bengaluru", "Karnataka", "XYZB0000141", "560011"),
    ("MH-022", "Kothrud", "Pune", "Maharashtra", "XYZB0000222", "411038"),
    ("TN-007", "Adyar", "Chennai", "Tamil Nadu", "XYZB0000071", "600020"),
    ("DL-003", "Karol Bagh", "Delhi", "Delhi", "XYZB0000033", "110005"),
]


def _csv(rows: list[tuple]) -> bytes:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode()


def _xlsx(rows: list[tuple]) -> bytes:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


GENERATORS = {
    "ap_sale_deed_scanned.pdf": lambda: scanned(deed_pdf(AP_DEED), skew=1.2, specks=80, seed=11),
    "mh_sale_deed.docx": lambda: deed_docx(MH_DEED),
    "lost_deed_newspaper_notice.pdf": lambda: notice_pdf(LOST_DEED_NOTICE),
    "municipal_tender_notice.pdf": lambda: notice_pdf(TENDER_NOTICE),
    "kyc_customers.xlsx": lambda: _xlsx(KYC_ROWS),
    "loan_accounts.json": lambda: json.dumps(LOANS, indent=2).encode(),
    "employee_payroll.csv": lambda: _csv(PAYROLL_ROWS),
    "branch_directory.csv": lambda: _csv(BRANCH_ROWS),
    "property_tax_receipt_negative.pdf": lambda: notice_pdf(PROPERTY_TAX_RECEIPT),
    "salary_slip_negative.pdf": lambda: notice_pdf(SALARY_SLIP),
    "payslip_table_negative.pdf": lambda: _mono_pdf(PAYSLIP_TABLE),
}

AADHAARS = [p[6] for d in (AP_DEED, MH_DEED) for p in d["sellers"] + d["buyers"]] + [r[4] for r in KYC_ROWS[1:]]

if __name__ == "__main__":
    checksum = InAadhaarRecognizer()
    assert not [a for a in AADHAARS if checksum.validate_result(a.replace(" ", ""))], "an Aadhaar passes Verhoeff"
    out = Path(__file__).parent.parent / "samples"
    for name, make in GENERATORS.items():
        (out / name).write_bytes(make())
        print("wrote", out / name)
