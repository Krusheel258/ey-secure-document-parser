import io
import json
from collections import Counter

import pandas as pd

from app.processing.stages import pii, structured

VALID_AADHAAR = "4991 1866 5246"  # passes Verhoeff
FAILING_AADHAAR = "4991 1866 5247"  # last digit changed: fails Verhoeff, like the synthetic test data must


def entities_in(text):
    return {h.entity_type for h in pii.analyzer().analyze(text, language="en", entities=pii.ENTITIES)}


def test_aadhaar_needs_the_checksum():
    assert "IN_AADHAAR" in entities_in(f"Aadhaar {VALID_AADHAAR}")
    assert "IN_AADHAAR" not in entities_in(f"Aadhaar {FAILING_AADHAAR}")


def test_indian_mobile_is_a_phone_not_a_uk_nhs_number():
    assert entities_in("9876543210") == {"PHONE_NUMBER"}


def test_header_hints():
    assert pii.entity_from_header("Aadhaar No") == "IN_AADHAAR"
    assert pii.entity_from_header("account_holder_name") == "PERSON"
    assert pii.entity_from_header("bank_name") is None
    assert pii.entity_from_header("amount") is None


def test_header_masks_aadhaar_that_fails_the_checksum():
    df = pd.DataFrame({"aadhaar_no": [FAILING_AADHAAR]})
    structured.mask_table(df, Counter())
    assert df["aadhaar_no"][0] == "XXXX-XXXX-5247"


def test_column_vote_masks_every_cell_even_ones_ner_misses():
    df = pd.DataFrame({"party": ["Priya Sharma", "Ramesh Gowda", "Anil Kumar", "x7"]})  # header says nothing
    schema = structured.mask_table(df, counts := Counter())
    assert schema[0]["pii_entity"] == "PERSON" and schema[0]["detected_by"] == "values"
    assert set(df["party"]) == {"<PERSON>"} and counts["PERSON"] == 4


def test_city_column_is_not_masked():
    df = pd.DataFrame({"city": ["Bengaluru", "Chennai", "Mumbai"]})
    structured.mask_table(df, Counter())
    assert list(df["city"]) == ["Bengaluru", "Chennai", "Mumbai"]


def test_free_text_cell_scan():
    df = pd.DataFrame({"notes": ["call Ramesh on 9876543210", "paid in full"]})
    schema = structured.mask_table(df, counts := Counter())
    assert df["notes"][0] == "call <PERSON> on XXXXXX3210" and df["notes"][1] == "paid in full"
    assert schema[0]["detected_by"] == "cells" and counts == {"PERSON": 1, "PHONE_NUMBER": 1}


def test_ifsc_and_pincode_are_counted_not_masked():
    df = pd.DataFrame({"ifsc": ["SBIN0001234"], "pincode": ["560001"]})
    structured.mask_table(df, counts := Counter())
    assert df.iloc[0].tolist() == ["SBIN0001234", "560001"] and counts == {"IFSC": 1, "IN_PINCODE": 1}


def test_json_and_xlsx_become_tables():
    rows = [{"name": "Priya Sharma", "contact": {"mobile": "9876543210"}}]
    result = structured.process(".json", json.dumps(rows).encode())
    assert result["tables"][0]["records"] == [{"name": "<PERSON>", "contact.mobile": "XXXXXX3210"}]

    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as w:
        pd.DataFrame({"pan": ["ABCPE1234F"]}).to_excel(w, sheet_name="kyc", index=False)
        pd.DataFrame({"amount": ["100"]}).to_excel(w, sheet_name="totals", index=False)
    result = structured.process(".xlsx", buf.getvalue())
    assert [t["name"] for t in result["tables"]] == ["kyc", "totals"]
    assert result["tables"][0]["records"] == [{"pan": "XXXXXX234F"}]
