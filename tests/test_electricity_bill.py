from app.processing import pipeline
from app.processing.extraction.electricity_bill import extractor
from app.processing.privacy import pii
from app.processing.reading import reader
from synthetic.eb_bills import (
    BESCOM_BILL,
    TSSPDCL_BILL,
    bescom_pdf,
    msedcl_pdf,
    tangedco_pdf,
    tsspdcl_pdf,
)


def run(pdf: bytes):
    return pipeline.process_text(*reader.extract(pdf))


def test_four_boards_four_layouts_same_fields():
    boards = ((bescom_pdf(), "BESCOM", "2153.84"), (tangedco_pdf(), "TANGEDCO", "1455.50"),
              (msedcl_pdf(), "MSEDCL", "1800.90"),  # MSEDCL = one YAML file, no code
              (tsspdcl_pdf(), "TSSPDCL", "1760.70"))  # grid layout: labels above values
    for pdf, board, total in boards:
        result, originals = run(pdf)
        fields = result["extracted_fields"]
        assert fields["board_name"] == board and fields["total_amount"] == total
        assert None not in fields.values() and result["validation_errors"] == [] and result["warnings"] == []
        assert fields["consumer_name"] == "<PERSON_1>" and originals["<PERSON_1>"] in ("Priya Sharma", "Anil Kumar", "Sneha Patil", "Ravi Teja Reddy")


def test_grid_labels_above_values_and_other_charges_balance_the_total():
    fields = run(tsspdcl_pdf())[0]["extracted_fields"]
    assert (fields["bill_date"], fields["due_date"], fields["units_consumed"]) == ("2026-12-05", "2026-12-20", "278")
    charges = {c["label"]: c["amount"] for c in fields["other_charges"]}
    assert charges["Fuel Adjustment Charge (FAC)"] == "38.70" and charges["Prompt Payment Rebate"] == "-20.00"
    assert len(charges) == 5

    no_rebate = {**TSSPDCL_BILL, "other": [c for c in TSSPDCL_BILL["other"] if "Rebate" not in c[0]]}
    assert run(tsspdcl_pdf(no_rebate))[0]["validation_errors"] == [  # total still printed as 1760.70: off by 20
        "total_amount 1760.70 ≠ fixed + energy + taxes + other charges (1780.70)"]


def test_a_subtotal_is_not_counted_as_another_charge():
    text = ("TSSPDCL\nEnergy Charges   Rs. 100.00\nFixed Charges   Rs. 50.00\nElectricity Duty   Rs. 10.00\n"
            "Total Current Charges   Rs. 160.00\nNet Amount Payable   Rs. 160.00")
    result, _ = pipeline.process_text([text])
    assert result["extracted_fields"]["other_charges"] == [] and result["validation_errors"] == []


def test_tangedco_period_and_dates_use_its_own_format():
    fields = run(tangedco_pdf())[0]["extracted_fields"]
    assert (fields["billing_period_start"], fields["billing_period_end"], fields["due_date"]) == \
        ("2026-09-01", "2026-10-31", "2026-11-25")


def test_wrong_arithmetic_is_flagged():
    bad = {**BESCOM_BILL, "total": "2500.00"}
    result, _ = run(bescom_pdf(bad))
    assert result["validation_errors"] == ["total_amount 2500.00 ≠ fixed + energy + taxes + other charges (2153.84)"]


def test_units_mismatch_is_flagged():
    text = reader.extract(bescom_pdf())[0][0].replace("Units Consumed (Net Consumption): 268", "Units Consumed (Net Consumption): 300")
    result, _ = pipeline.process_text([text])
    assert result["validation_errors"] == ["units_consumed 300 ≠ current − previous reading (268)"]


def test_empty_label_does_not_steal_the_next_value():
    text = "BESCOM\nFixed Charges:\nEnergy Charges: Rs. 1756.00\nNet Amount Payable: Rs. 1756.00"
    fields = extract(text)["extracted_fields"]
    assert fields["fixed_charges"] is None and fields["energy_charges"] == "1756.00"


def test_value_printed_below_its_label_is_found():
    fields = extract("BESCOM\nFixed Charges:\nRs. 220.00")["extracted_fields"]
    assert fields["fixed_charges"] == "220.00"


def test_warnings_never_quote_document_text():
    result = extract("BESCOM\nDue Date:\nPriya Sharma\nName: Priya Sharma")
    assert "Priya" not in str(result["warnings"]) and "due_date: not found" in result["warnings"]


def extract(text):  # field-extraction tests on snippets: skip the classifier (it needs a whole bill's words)
    return extractor.extract(text, pii.Tokens())[0]


def test_every_field_says_how_sure_we_are_and_where_it_came_from():
    result = run(tsspdcl_pdf())[0]
    meta = result["field_confidence"]
    assert meta["total_amount"] == {"confidence": 0.95, "source": "deterministic"}  # digital text layer
    assert set(meta) == set(result["extracted_fields"])
    assert all(m["source"] in {"deterministic", "ocr_rule", "llm", "local_model"} for m in meta.values())


def test_an_amount_the_llm_filled_is_checked_like_one_we_read():
    import json

    from app.processing.llm.gateway import LlmGateway
    from app.processing.llm.providers.mock import MockProvider
    pages, method = reader.read(bescom_pdf(BESCOM_BILL | {"total": ""}))  # the rules can't find a total
    wrong_total = json.dumps({"total_amount": "9999.00"})  # parts add up to 2153.84
    result, _ = pipeline.process_text([reader.text_of(p) for p in pages], method,
                                      gateway=LlmGateway(MockProvider(wrong_total)))
    assert result["field_confidence"]["total_amount"]["source"] == "llm"
    assert any("total" in e for e in result["validation_errors"])
