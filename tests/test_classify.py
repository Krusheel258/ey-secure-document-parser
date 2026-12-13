from app.processing import pipeline
from app.processing.classification import classifier
from app.processing.privacy import sensitivity

DEED = """SALE DEED
This Deed of Sale is executed at Chennai on 12-03-2024.
The Vendor Thiru Ramesh Kumar sells to the Purchaser Tmt Lakshmi Devi the property in the Schedule of Property
for a sale consideration of Rs. 45,00,000. Registered before the Sub-Registrar, Tambaram."""

GAZETTE = """THE GAZETTE OF INDIA
EXTRAORDINARY
Ministry of Power
NOTIFICATION
New Delhi, the 5th March, 2025
S.O. 1021(E).- The Central Government hereby notifies the revised tariff policy.
F. No. 23/2/2024-R&R  Joint Secretary"""

TITLE_NOTICE = """PUBLIC NOTICE
Notice is hereby given that my client intends to purchase the property described below from Sri Mahesh Rao,
who claims to be the absolute owner under a sale deed. Any person having any objection or claim shall
contact the undersigned within 7 days. Schedule of Property: Survey No. 45/2. Phone 9876543210."""


def run(text):
    return pipeline.process_text([text])[0]


def test_sensitivity_comes_from_the_data_not_the_type():
    # the same deed: RESTRICTED because of the Aadhaar in it, not because it says "SALE DEED"
    assert (run(DEED)["document_type"], run(DEED)["sensitivity"]) == ("SALE_DEED", "CONFIDENTIAL")  # type minimum
    with_aadhaar = run(DEED + " Vendor Aadhaar 2341 2341 2346.")
    assert with_aadhaar["sensitivity"] == "RESTRICTED" and "government ID" in with_aadhaar["processing_trace"][-1]["rule"]


def test_gazette_is_public_even_though_it_names_an_officer():
    result = run(GAZETTE)
    assert (result["document_type"], result["sensitivity"]) == ("PUBLIC_NOTICE", "PUBLIC")


def test_title_verification_notice_is_a_confidential_notice_not_a_deed():
    # its body says "sale deed" + "schedule of property" + "purchase": the title decides
    result = run(TITLE_NOTICE)
    assert (result["document_type"], result["sensitivity"]) == ("PUBLIC_NOTICE", "CONFIDENTIAL")


def test_keywords_match_whole_words_only():
    # "lien" sits inside "client"
    assert classifier._found(["lien"], "our client list") == set()
    assert sensitivity.markers_in("circular to all client offices") == []


def test_body_keywords_need_min_hits():
    assert classifier.classify("Note\nthe vendor called")[0] == "UNKNOWN"  # one deed word is not a deed
    assert classifier.classify("Agreement\nvendor, purchaser and sale consideration agreed")[0] == "SALE_DEED"


def test_unknown_or_empty_is_confidential():
    for text in ("Some note about tariffs", ""):
        result, originals = pipeline.process_text([text])
        assert result["document_type"] == "UNKNOWN" and result["sensitivity"] == "CONFIDENTIAL" and originals == {}


def test_eb_bill_still_routes_to_its_extractor():
    result = run("BESCOM\nBill Date: 01-02-2025\nNet Amount Payable: Rs. 500.00")
    assert result["document_type"] == "EB_BILL" and "fields" in result


def test_deed_mentioning_bescom_is_a_deed_and_gazette_name_change_is_private():
    # review 12-14: Karnataka deeds name the BESCOM connection; gazette Part IV names private citizens
    deed = "SALE DEED\nSri Ramesh Gowda, the Vendor, sells with BESCOM electricity connection RR No. 1234."
    assert run(deed)["document_type"] == "SALE_DEED"
    name_change = ("THE GAZETTE OF INDIA\nPART IV\nCHANGE OF NAME\nI, Ramesh Kumar, S/o Suresh Kumar, residing at "
                   "12 MG Road, Bengaluru, have changed my name to Ramesh K. Gowda.")
    assert (run(name_change)["document_type"], run(name_change)["sensitivity"]) == ("PUBLIC_NOTICE", "CONFIDENTIAL")
