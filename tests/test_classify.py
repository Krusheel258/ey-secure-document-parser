from app.processing import pipeline
from app.processing.classification import classifier
from app.processing.privacy import sensitivity
from app.processing.text_match import words_in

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
F. No. 23/2/2024-R&R  Sanjay G. Karndhar, Joint Secretary"""

TITLE_NOTICE = """PUBLIC NOTICE
Notice is hereby given that my client intends to purchase the property described below from Sri Mahesh Rao,
who claims to be the absolute owner under a sale deed. Any person having any objection or claim shall
contact the undersigned within 7 days. Schedule of Property: Survey No. 45/2. Phone 9876543210."""


def run(text):
    return pipeline.process_text([text])[0]


def rule_of(result):
    return next(s["rule"] for s in result["processing_trace"] if s["stage"] == "sensitivity")


def test_sensitivity_is_the_stricter_of_found_and_expected_data():
    # no PAN/Aadhaar detected in this deed, but every sale deed carries them (Rule 114B): a miss can't lower it
    deed = run(DEED)
    assert deed["sensitivity_level"] == "RESTRICTED" and "expected in every SALE_DEED" in rule_of(deed)
    found = run(DEED + " Vendor Aadhaar 9999 4105 7058.")
    assert found["sensitivity_level"] == "RESTRICTED" and rule_of(found).startswith("found: government ID")


def test_gazette_naming_an_officer_is_internal():
    result = run(GAZETTE)  # names only, no private-person markers → INTERNAL: redacted before any LLM
    assert (result["document_type"], result["sensitivity_level"]) == ("PUBLIC_NOTICE", "INTERNAL")


def test_title_verification_notice_is_a_confidential_notice_not_a_deed():
    # its body says "sale deed" + "schedule of property" + "purchase": the title decides
    result = run(TITLE_NOTICE)
    assert (result["document_type"], result["sensitivity_level"]) == ("PUBLIC_NOTICE", "CONFIDENTIAL")


def test_keywords_match_whole_words_only():
    # "lien" sits inside "client"
    assert words_in(["lien"], "our client list") == []
    assert sensitivity.markers_in("circular to all client offices") == []


def test_one_own_word_is_not_enough_three_are():
    assert classifier.classify_text("Note\nthe vendor called").label == "UNKNOWN"  # one deed word is not a deed
    assert classifier.classify_text("Agreement\nvendor, purchaser and sale consideration agreed").label == "SALE_DEED"


def test_unknown_or_empty_never_goes_to_an_external_llm():
    for text in ("Some note about tariffs", ""):
        result, originals = pipeline.process_text([text])
        assert result["document_type"] == "UNKNOWN" and result["sensitivity_level"] == "RESTRICTED" and originals == {}


def test_eb_bill_still_routes_to_its_extractor():
    result = run("BESCOM\nBill Date: 01-02-2025\nUnits Consumed: 120 kWh\nNet Amount Payable: Rs. 500.00")
    assert result["document_type"] == "EB_BILL" and "extracted_fields" in result


def test_deed_mentioning_bescom_is_a_deed_and_gazette_name_change_is_private():
    # review 12-14: Karnataka deeds name the BESCOM connection; gazette Part IV names private citizens
    deed = ("SALE DEED\nSri Ramesh Gowda, the Vendor, sells to Smt Kavya Rao, the Purchaser, for a sale consideration of "
            "Rs. 60,00,000, with BESCOM electricity connection RR No. 1234 and meter no. 55. Stamp duty paid.")
    assert run(deed)["document_type"] == "SALE_DEED"
    name_change = ("THE GAZETTE OF INDIA\nPART IV\nCHANGE OF NAME\nI, Ramesh Kumar, S/o Suresh Kumar, residing at "
                   "12 MG Road, Bengaluru, have changed my name to Ramesh K. Gowda.")
    assert (run(name_change)["document_type"], run(name_change)["sensitivity_level"]) == ("PUBLIC_NOTICE", "CONFIDENTIAL")


def test_rental_agreement_with_legal_boilerplate_is_unknown_not_a_notice():
    rental = ("RENTAL AGREEMENT\nThis agreement dated 01-04-2025 is hereby made between the owner and the tenant, "
              "as directed by the department rules. The tenant shall pay monthly rent of Rs. 15,000.")
    assert classifier.classify_text(rental).label == "UNKNOWN"
