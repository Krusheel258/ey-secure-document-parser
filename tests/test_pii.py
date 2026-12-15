import io
import json
from collections import Counter

import pandas as pd
from presidio_analyzer import RecognizerResult

from app.processing.extraction import tables
from app.processing.privacy import pii
from app.processing.privacy.engine import filter_hits
from app.processing.privacy.tokens import Tokens

VALID_AADHAAR = "9999 4105 7058"  # UIDAI sandbox test number: passes Verhoeff, belongs to no real person
FAILING_AADHAAR = "4991 1866 5247"  # last digit changed: fails Verhoeff, like the synthetic test data must


def entities_in(text):
    return {h.entity_type for h in pii.analyzer().analyze(text, language="en", entities=pii.ENTITIES)}


def test_aadhaar_needs_the_checksum_or_its_label():
    assert "IN_AADHAAR" in entities_in(f"ID {VALID_AADHAAR}")
    assert "IN_AADHAAR" not in entities_in(f"ID {FAILING_AADHAAR}")  # a bare 12-digit number: checksum decides
    assert "IN_AADHAAR" in entities_in(f"Aadhaar {FAILING_AADHAAR}")  # Labelled fake Aadhaar still matches.


def test_indian_mobile_is_a_phone_not_a_uk_nhs_number():
    assert entities_in("9876543210") == {"PHONE_NUMBER"}


def test_header_hints():
    assert pii.entity_from_header("Aadhaar No") == "IN_AADHAAR"
    assert pii.entity_from_header("account_holder_name") == "PERSON"
    assert pii.entity_from_header("bank_name") is None
    assert pii.entity_from_header("contact_person") == "PERSON"  # the name wins over "contact"
    assert pii.entity_from_header("amount") is None


def test_aadhaar_that_fails_the_checksum_is_caught_by_the_number_check_and_named_by_the_header():
    df = pd.DataFrame({"aadhaar_no": [FAILING_AADHAAR]})
    schema = tables.mask_table(df, Counter(), pii.Tokens())
    assert df["aadhaar_no"][0] == "XXXX XXXX XXXX" and schema[0]["detected_by"] == "numbers"


def test_data_beats_a_lying_header():
    df = pd.DataFrame({"mobile": ["Priya Sharma", "Ramesh Gowda"]})  # header says phone, cells are names
    schema = tables.mask_table(df, Counter(), pii.Tokens())
    assert schema[0]["pii_entity"] == "PERSON" and list(df["mobile"]) == ["<PERSON_1>", "<PERSON_2>"]


def test_column_vote_masks_every_cell_even_ones_ner_misses():
    df = pd.DataFrame({"party": ["Priya Sharma", "Ramesh Gowda", "Anil Kumar", "x7"]})  # header says nothing
    schema = tables.mask_table(df, counts := Counter(), pii.Tokens())
    assert schema[0]["pii_entity"] == "PERSON" and schema[0]["detected_by"] == "values"
    assert list(df["party"]) == ["<PERSON_1>", "<PERSON_2>", "<PERSON_3>", "<PERSON_4>"] and counts["PERSON"] == 4


def test_long_number_column_is_masked_without_the_model_amounts_are_not():
    df = pd.DataFrame({"ref": ["9876543210", "+91 91234 56780"], "amount": ["1250.50", "300"]})
    schema = tables.mask_table(df, Counter(), pii.Tokens())
    assert schema[0]["detected_by"] == "numbers" and list(df["ref"]) == ["<ID_NUMBER_1>", "<ID_NUMBER_2>"]
    assert list(df["amount"]) == ["1250.50", "300"]


def test_city_column_is_not_masked():
    df = pd.DataFrame({"city": ["Bengaluru", "Chennai", "Mumbai"]})
    tables.mask_table(df, Counter(), pii.Tokens())
    assert list(df["city"]) == ["Bengaluru", "Chennai", "Mumbai"]


def test_free_text_cell_scan():
    df = pd.DataFrame({"notes": ["call Ramesh on 9876543210", "paid in full"]})
    schema = tables.mask_table(df, counts := Counter(), pii.Tokens())
    assert df["notes"][0] == "call <PERSON_1> on <PHONE_NUMBER_1>" and df["notes"][1] == "paid in full"
    assert schema[0]["detected_by"] == "cells" and counts == {"PERSON": 1, "PHONE_NUMBER": 1}


def test_ifsc_and_pincode_are_counted_not_masked():
    df = pd.DataFrame({"ifsc": ["SBIN0001234"], "pincode": ["560001"]})
    tables.mask_table(df, counts := Counter(), pii.Tokens())
    assert df.iloc[0].tolist() == ["SBIN0001234", "560001"] and counts == {"IFSC": 1, "IN_PINCODE": 1}


def test_json_and_xlsx_become_tables():
    rows = [{"name": "Priya Sharma", "contact": {"mobile": 9876543210}, "units": 42}, {"name": "Anil Kumar"}]
    result, originals = tables.process(".json", json.dumps(rows).encode())
    # numbers stay as written even when a record lacks the field
    assert result["extracted_fields"]["tables"][0]["records"] == [
        {"name": "<PERSON_1>", "contact.mobile": "<PHONE_NUMBER_1>", "units": "42"},
        {"name": "<PERSON_2>", "contact.mobile": "", "units": ""},
    ]
    assert originals["<PHONE_NUMBER_1>"] == "9876543210" and result["sensitivity_level"] == "CONFIDENTIAL"

    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as w:
        pd.DataFrame({"pan": ["ABCPE1234F"]}).to_excel(w, sheet_name="kyc", index=False)
        pd.DataFrame({"amount": ["100"]}).to_excel(w, sheet_name="totals", index=False)
    result, _ = tables.process(".xlsx", buf.getvalue())
    assert [t["name"] for t in result["extracted_fields"]["tables"]] == ["kyc", "totals"]
    # RESTRICTED → PAN masked (redaction.yaml by_level)
    assert result["extracted_fields"]["tables"][0]["records"] == [{"pan": "XXXXXXXXXX"}]


def test_same_value_same_token_and_aadhaar_is_never_vaulted():
    rows = [{"holder": "Priya Sharma", "aadhaar": VALID_AADHAAR, "ref": "123456789012"},
            {"holder": "Priya Sharma", "aadhaar": "12", "ref": "123456789012"}]
    result, originals = tables.process(".json", json.dumps(rows).encode())
    records = result["extracted_fields"]["tables"][0]["records"]
    assert records[0]["holder"] == records[1]["holder"] == "<PERSON_1>"  # rows still join on the token
    assert records[0]["aadhaar"] == "XXXX XXXX XXXX" and records[1]["aadhaar"] == "XX"
    assert records[0]["ref"] == "XXXXXXXXXXXX"  # unlabelled 12 digits: treated as Aadhaar, not vaulted
    assert set(originals.values()) == {"Priya Sharma"}


def test_no_personal_data_is_internal():
    result, originals = tables.process(".csv", b"ifsc,amount\nSBIN0001234,100\n")
    assert result["sensitivity_level"] == "INTERNAL" and originals == {}
    assert [s["stage"] for s in result["processing_trace"]] == ["parse", "detect_pii", "tokenize", "sensitivity"]


def test_labelled_values_catch_what_patterns_and_ner_miss():
    text = ("Sri Ramesh Kumar, S/o Thiru Venkatesan, Aadhaar No. 4991 1866 5247, residing at 12, MG Road, "
            "Jayanagar, Bengaluru - 560041, hereinafter called the VENDOR. Survey No. 45/2A.")
    tokens = pii.Tokens()
    out, _counts = pii.redact_text(text, tokens)
    for raw in ("Ramesh", "Venkatesan", "4991", "MG Road", "45/2A"):
        assert raw not in out
    assert "XXXX XXXX XXXX" in out  # an invalid-checksum Aadhaar is still an Aadhaar: masked, never vaulted
    assert "4991 1866 5247" not in tokens.originals.values()
    assert "560041" in out  # pincode kept (not identifying on its own)


def test_labelled_rules_leave_plain_numbers_alone():
    _out, counts = pii.redact_text("Units consumed 245 in period 2026-10-01 to 2026-10-31. Total Rs. 1,234.", pii.Tokens())
    assert not counts


def test_words_dates_and_serial_numbers_are_not_pii():
    # each line is shaped on a false alarm from a real government PDF (Electricity Act, MNRE memo)
    text = ("a generating company which the Central Government may notify\n"
            "O.M. dated 02.01.2019, valid till 30.07.2029, Gandhinagar 382455\n"
            "notice addressed to the owner or occupier\n"
            "S. No. 114 | Avaada Electro | 500 MW")
    _, hits = pii.redact_text(text, pii.Tokens())
    assert not {"IN_PAN", "PHONE_NUMBER", "ADDRESS", "SURVEY_NUMBER"} & set(hits)
    _, hits = pii.redact_text("PAN: ABCPK1234F, phone 011-20849047, Survey No. 56/2", pii.Tokens())
    assert {"IN_PAN", "PHONE_NUMBER", "SURVEY_NUMBER"} <= set(hits)  # the real shapes still count


def test_a_lowercase_pan_is_still_a_pan():
    assert "abcpk1234f" not in pii.redact_text("pan: abcpk1234f", pii.Tokens())[0]


def test_notice_fields_are_redacted_like_the_text():
    from app.processing import pipeline
    from app.processing.llm.gateway import LlmGateway
    from app.processing.llm.providers.mock import MockProvider
    text = ("PUBLIC NOTICE\nSmt. Lakshmi Devi, Ph 9876543210, Karnataka Housing Board\n"
            "Ref. No. KHB/2026/114 dated 03-11-2026\nNotice is hereby given that Survey No. 45/2 is for sale.\n")
    reply = json.dumps({"title": None, "issuing_authority": None, "notice_date": None, "reference_number": None,
                        "summary": "A notice."})
    result, _ = pipeline.process_text([text], gateway=LlmGateway(MockProvider(reply)))
    out = json.dumps(result["extracted_fields"]) + json.dumps(result["redacted_text"])
    assert "Lakshmi" not in out and "9876543210" not in out
    assert "Housing Board" in result["extracted_fields"]["issuing_authority"]  # the organisation stays readable


def test_a_headerless_csv_does_not_leak_its_first_row_as_column_names():
    csv = (b"Ramesh Kumar,9876543210,ABCPK1234F\nSavitha Rao,9123456780,AMQPG4321H\n"
           b"Arjun Nair,9988776655,BXZPK5678L\n")
    result, _ = tables.process(".csv", csv)
    out = json.dumps(result)
    assert not [v for v in ("Ramesh", "9876543210", "ABCPK1234F") if v in out]


def test_an_address_column_is_personal_data():
    csv = b"address\n12 MG Road Bengaluru 560001\n4 Temple Street Chennai 600004\n"
    result, _ = tables.process(".csv", csv)
    assert result["sensitivity_level"] == "CONFIDENTIAL"


def test_a_name_with_one_ocr_slip_is_still_a_name_but_a_code_is_not():
    shape = pii.SHAPE["PERSON"]
    assert shape.fullmatch("Ramesh Ku1karni") and not shape.fullmatch("SBIN0001234") and not shape.fullmatch("7712345678")


def test_a_name_running_into_an_office_line_is_cut_not_dropped():
    text = "Ramesh Kumar\nBoard Office"
    hit = RecognizerResult("PERSON", 0, len(text), 0.85)
    kept = filter_hits([hit], text, Tokens())
    assert [text[h.start:h.end] for h in kept] == ["Ramesh Kumar"]


def test_a_name_wrapped_over_two_lines_is_hidden_in_full():
    text = "from Sri. YELLAPRAGADA VENKATA\n           RAMANA, S/o. late"
    hit = RecognizerResult("PERSON", 10, text.index(","), 0.85)
    assert [text[h.start:h.end] for h in filter_hits([hit], text, Tokens())] == ["YELLAPRAGADA VENKATA", "RAMANA"]


def test_a_known_name_is_hidden_however_it_is_punctuated_or_cased():
    tokens = Tokens()
    tokens.hidden["Channabasavaiah H.R."] = "<PERSON_1>"
    assert pii.replace_known("Party: CHANNABASAVAIAH H R AND OTHER", tokens) == "Party: <PERSON_1> AND OTHER"
    assert pii.replace_known("Channabasavaiah H.R. signs", tokens) == "<PERSON_1> signs"


def test_an_ocr_misspelling_of_an_extracted_name_is_hidden_too():
    tokens = Tokens()
    token = tokens("PERSON", "GIRITAMMA")
    text, _ = pii.redact_pages(["SELLERS: 2. (GIRIJAMMA) of Hoskote"], tokens)
    assert "GIRIJAMMA" not in text[0] and token in text[0] and "GIRIJAMMA" in tokens.hidden


def test_the_shared_analyzer_gives_the_same_hits_under_concurrent_threads():
    import concurrent.futures as cf

    texts = [f"Sri Ramesh Kumar, residing at {i} Gandhi Street, phone 98765432{i:02d}" for i in range(12)]

    def hits(t):
        return sorted((h.entity_type, h.start, h.end) for h in pii.analyzer().analyze(t, language="en", entities=pii.ENTITIES))

    alone = [hits(t) for t in texts]
    with cf.ThreadPoolExecutor(4) as ex:
        assert list(ex.map(hits, texts)) == alone


def test_a_bill_whose_name_was_missed_never_reaches_the_llm():
    from app.processing import pipeline
    from app.processing.llm.gateway import LlmGateway
    from app.processing.llm.providers.mock import MockProvider
    spy = MockProvider("{}")
    text = "TSSPDCL SPOT BILL\nUSC No\nUnits 183\nEnergy Charges 819.50\nBill Amount 925.48\n"  # no name, no address
    result, _ = pipeline.process_text([text], gateway=LlmGateway(spy))
    assert result["document_type"] == "EB_BILL" and spy.sent == []
    assert "expected personal data not found" in " ".join(result["warnings"])
    assert result["redacted_text"] is None  # a missed name may be in the text, so it is withheld too


def test_labelled_bank_account_and_uan_are_hidden():
    pages, _ = pii.redact_pages(["PAYSLIP\nBank A/c No: 50100277341892   UAN: 101722349981\nNet Pay: 36,920.00"],
                                Tokens())
    text = " ".join(pages)
    assert "50100277341892" not in text and "101722349981" not in text and "36,920.00" in text


def test_a_known_number_glued_to_letters_is_still_replaced():
    from app.processing.privacy.redactor import replace_known
    tokens = Tokens()
    tokens.hidden["170019284563"] = "<ACCOUNT_NUMBER_1>"
    assert replace_known("Beneficiary Account Number: MSEDCL170019284563", tokens).endswith("MSEDCL<ACCOUNT_NUMBER_1>")
    assert replace_known("ref 91700192845631", tokens) == "ref 91700192845631"  # never inside a longer number
    tokens.hidden["9"] = "<SURVEY_NUMBER_1>"
    assert replace_known("Land of <PERSON_9>", tokens) == "Land of <PERSON_9>"  # a short number never inside a token


def test_people_nested_in_a_json_list_are_hidden():
    doc = {"branch": "Kothrud", "accounts": [
        {"loan_account": "HL00918273", "borrower": {"name": "Sameer Joshi", "mobile": "9922334455"}},
        {"loan_account": "HL00918274", "borrower": {"name": "Ritu Agarwal", "mobile": "9890011223"}}]}
    result, _ = tables.process(".json", json.dumps(doc).encode())
    shown = json.dumps(result)
    assert not [v for v in ("Sameer Joshi", "Ritu Agarwal", "9922334455", "9890011223") if v in shown]


def test_an_unknown_document_releases_no_text():
    from app.processing import pipeline
    result, _ = pipeline.process_text(["EMPNAME                 Asha Verghese           STD DAYS        30.00\nNET PAY 41,000"])
    assert result["document_type"] == "UNKNOWN" and result["redacted_text"] is None
    assert "Asha" not in str(result)


def test_more_indian_ids_are_found():
    from app.processing.privacy.engine import ENTITIES
    text = "Passport No: K8823451, Voter ID: ABC1234567, Vehicle No: KA05MN1234, GSTIN: 29ABCDE1234F1Z5"
    found = {h.entity_type for h in pii.analyzer().analyze(text, language="en", entities=ENTITIES)}
    assert {"IN_PASSPORT", "IN_VOTER", "IN_VEHICLE_REGISTRATION", "IN_GSTIN"} <= found
