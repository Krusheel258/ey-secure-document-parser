"""End-to-end evaluation & performance benchmark on the synthetic dataset.
Produces exact field accuracy, PII precision/recall, and 5-page scanned PDF latency numbers for EVALUATION.md.

    .venv/bin/python -m eval.run_eval
"""
import json
import re
import time
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pymupdf

from app.domain.document import Document
from app.processing import pipeline
from app.processing.classification.classifier import classify_text
from app.processing.privacy import document_redaction, pii
from app.processing.reading import reader
from synthetic.eb_bills import (
    BESCOM_BILL,
    MSEDCL_BILL,
    TANGEDCO_BILL,
    TSSPDCL_BILL,
    bescom_pdf,
    msedcl_pdf,
    photo_png,
    scanned,
    tangedco_pdf,
    tsspdcl_pdf,
)
from synthetic.public_notices import GAZETTE, TITLE_NOTICE, notice_pdf
from synthetic.sale_deeds import KA_DEED, TN_DEED, deed_docx, deed_pdf

NER_CASES = Path(__file__).parent / "ner_cases.json"
CLASSIFIER_CASES = Path(__file__).parent / "classifier_cases.json"


DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d %B, %Y", "%d %B %Y")


def _as_date(v: object) -> date | None:
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", str(v).strip())  # "5th March, 2025"
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def _as_number(v: object) -> Decimal | None:
    try:
        return Decimal(str(v).replace(",", ""))
    except InvalidOperation:
        return None


def same(got: object, want: object) -> bool:
    """Exact match: None only equals None; dates and numbers by value, text by words (case and spacing ignored)."""
    if want is None or got is None:
        return got is None and want is None
    for parse in (_as_date, _as_number):
        if (g := parse(got)) is not None and (w := parse(want)) is not None:
            return g == w
    return " ".join(str(got).casefold().split()) == " ".join(str(want).casefold().split())


def _letters(v: object) -> str:
    return re.sub(r"[\W_]+", "", str(v)).casefold()


def _flat(value: object, key: str = "") -> dict:
    """Nested output → {"sellers[1].address": …} so every leaf is compared on its own."""
    if isinstance(value, dict):
        return {k: v for sub, item in value.items() for k, v in _flat(item, f"{key}.{sub}" if key else sub).items()}
    if isinstance(value, list):
        return {k: v for i, item in enumerate(value) for k, v in _flat(item, f"{key}[{i}]").items()}
    return {key: value}


def _score(name: str, res: dict, restored: dict, expected: dict, elapsed: float, **extra: object) -> dict:
    misses = [k for k, want in expected.items() if not same(restored.get(k), want)]
    # reported apart, never counted as matched: OCR drops a "-", a regex trims "Sq. Ft." to "Sq. Ft"
    punct_only = [k for k in misses if restored.get(k) is not None and expected[k] is not None
                  and _letters(restored[k]) == _letters(expected[k])]
    return {"doc": name, "type": res["document_type"], "level": res["sensitivity_level"],
            "matched": len(expected) - len(misses), "total": len(expected), "misses": misses,
            "punctuation_only": punct_only,
            "time_s": round(elapsed, 2), **extra}


def _eval_eb_bill(name: str, board: str, content: bytes, file_type: str, bill: dict, number_key: str) -> dict:
    t0 = time.perf_counter()
    res, originals, _ = pipeline.run_pipeline(Document("eval", file_type, "", 0), content)
    elapsed = time.perf_counter() - t0
    restored = pii.restore_tokens(res, originals)["extracted_fields"] or {}
    expected = {
        "board_name": board,
        "consumer_number": bill[number_key],
        "consumer_name": bill["name"],
        "service_address": bill["address"],
        "bill_date": bill["bill_date"],
        "due_date": bill["due_date"],
        "units_consumed": str(bill["current"] - bill["previous"]),
        "previous_reading": str(bill["previous"]),
        "current_reading": str(bill["current"]),
        "tariff_category": bill["tariff"],
        "fixed_charges": bill["fixed"],
        "energy_charges": bill["energy"],
        "taxes": bill.get("tax") or bill.get("duty"),
        "total_amount": bill["total"],
    }
    return _score(name, res, restored, expected, elapsed, errors=len(res["validation_errors"]))


def _eval_sale_deed(name: str, content: bytes, file_type: str, deed: dict) -> dict:
    t0 = time.perf_counter()
    res, originals, redacted = pipeline.run_pipeline(Document("eval", file_type, "", 0), content)
    elapsed = time.perf_counter() - t0
    restored = pii.restore_tokens(res, originals)["extracted_fields"] or {}
    expected = {
        "document_number": deed["doc_no"],
        "registration_date": deed["reg_date"],
        "sub_registrar_office": deed["sro"],
        # a party printed without an address shares the next party's ("Sri A … and Smt B …, residing at …")
        **{f"{role}[{i}].{k}": v for role in ("sellers", "buyers") for i, p in enumerate(deed[role])
           for k, v in (("name", p[1]), ("age", p[4]),
                        ("address", p[7] or next(q[7] for q in deed[role][i:] if q[7])))},
        "property_description.survey_number": deed["survey"],
        "property_description.extent": deed["extent"],
        **{f"boundaries.{k.lower()}": v for k, v in deed["boundaries"].items()},
        "sale_consideration": deed["amount"],
        "stamp_duty": deed["stamp_duty"],
        "registration_fee": deed["registration_fee"],
        # a witness's name without the honorific, like the parties' names
        **{f"witnesses[{i}]": w.split(maxsplit=1)[1] for i, w in enumerate(deed["witnesses"])},
    }
    return _score(name, res, _flat(restored), expected, elapsed, redacted_pdf=redacted is not None)


def _eval_notice(name: str, content: bytes, expected: dict) -> dict:
    t0 = time.perf_counter()
    res, originals, _ = pipeline.run_pipeline(Document("eval", ".pdf", "", 0), content)
    elapsed = time.perf_counter() - t0
    restored = (pii.restore_tokens(res, originals)["extracted_fields"] or {}) | {"level": res["sensitivity_level"]}
    return _score(name, res, restored, expected, elapsed)


def _eval_pii() -> dict:
    data = json.loads(NER_CASES.read_text())["cases"]
    tp = fn = fp = 0
    for case in data:
        tokens = pii.Tokens()
        out, counts = pii.redact_text(case["text"], tokens)
        expected = case["persons"]
        for person in expected:
            if person not in out:
                tp += 1
            else:
                fn += 1
        # count false positives on pure trap groups (persons == [])
        if not expected:
            fp += counts.get("PERSON", 0)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0

    # Structured / ID / context patterns
    id_checks = {
        "valid_aadhaar_verhoeff": "IN_AADHAAR" in {h.entity_type for h in pii.analyzer().analyze("ID 9999 4105 7058", language="en", entities=pii.ENTITIES)},
        "invalid_aadhaar_bare_rejected": "IN_AADHAAR" not in {h.entity_type for h in pii.analyzer().analyze("ID 4991 1866 5247", language="en", entities=pii.ENTITIES)},
        "invalid_aadhaar_labelled_caught": "IN_AADHAAR" in {h.entity_type for h in pii.analyzer().analyze("Aadhaar No. 4991 1866 5247", language="en", entities=pii.ENTITIES)},
        "pan_caught": "IN_PAN" in {h.entity_type for h in pii.analyzer().analyze("PAN: ABCPK1234F", language="en", entities=pii.ENTITIES)},
        "address_context_caught": "ADDRESS" in {h.entity_type for h in pii.analyzer().analyze("residing at 12 MG Road, Bengaluru - 560001", language="en", entities=pii.ENTITIES)},
        "survey_context_caught": "SURVEY_NUMBER" in {h.entity_type for h in pii.analyzer().analyze("Survey No. 45/2A", language="en", entities=pii.ENTITIES)},
        "false_positive_dates_clean": not ({"IN_PAN", "PHONE_NUMBER", "ADDRESS", "SURVEY_NUMBER"} & set(pii.redact_text("O.M. dated 02.01.2019 S. No. 114 generating company", pii.Tokens())[1])),
    }
    return {
        "person_tp": tp,
        "person_fn": fn,
        "person_trap_fp": fp,
        "person_precision": round(precision, 4),
        "person_recall": round(recall, 4),
        "id_checks_passed": sum(id_checks.values()),
        "id_checks_total": len(id_checks),
    }


def _bench_5page_scan() -> dict:
    # Build a 5-page scanned PDF from synthetic pages (realistic mixed bill + deed scans at 150 dpi)
    single = scanned(bescom_pdf(), dpi=150, skew=1.0, specks=80)
    five = pymupdf.open()
    with pymupdf.open(stream=single, filetype="pdf") as src:
        for _ in range(5):
            five.insert_pdf(src)
    pdf_5 = five.tobytes()
    five.close()

    t0 = time.perf_counter()
    pages, method = reader.read(pdf_5)
    t_ocr = time.perf_counter() - t0

    t1 = time.perf_counter()
    tokens = pii.Tokens()
    _res, _orig = pipeline.process_text([reader.text_of(p) for p in pages], method, tokens)
    t_nlp = time.perf_counter() - t1

    t2 = time.perf_counter()
    redacted, _step = document_redaction.redact(pdf_5, pages, tokens.hidden)
    t_redact = time.perf_counter() - t2

    # Digital 3-page baseline (TN deed)
    t3 = time.perf_counter()
    pipeline.run_pipeline(Document("eval", ".pdf", "", 0), deed_pdf(TN_DEED))
    t_digital = time.perf_counter() - t3

    return {
        "pages": 5,
        "ocr_read_s": round(t_ocr, 2),
        "classify_extract_ner_s": round(t_nlp, 2),
        "redact_verify_s": round(t_redact, 2),
        "total_5page_scan_s": round(t_ocr + t_nlp + t_redact, 2),
        "redacted_produced": redacted is not None,
        "digital_3page_deed_s": round(t_digital, 2),
    }


def main() -> None:
    pii.warmup()
    clf_cases = json.loads(CLASSIFIER_CASES.read_text())
    clf_ok = sum(1 for c in clf_cases if classify_text(c["text"]).label == c["expected"])

    extraction = [
        _eval_eb_bill("BESCOM (digital)", "BESCOM", bescom_pdf(), ".pdf", BESCOM_BILL, "account_id"),
        _eval_eb_bill("TANGEDCO (digital)", "TANGEDCO", tangedco_pdf(), ".pdf", TANGEDCO_BILL, "sc_no"),
        _eval_eb_bill("MSEDCL (digital)", "MSEDCL", msedcl_pdf(), ".pdf", MSEDCL_BILL, "consumer_no"),
        _eval_eb_bill("TSSPDCL (grid)", "TSSPDCL", tsspdcl_pdf(), ".pdf", TSSPDCL_BILL, "service_no"),
        _eval_eb_bill("TANGEDCO (noisy scan)", "TANGEDCO", scanned(tangedco_pdf(), dpi=150, skew=1.5, specks=150), ".pdf", TANGEDCO_BILL, "sc_no"),
        _eval_eb_bill("TSSPDCL (photo PNG)", "TSSPDCL", photo_png(tsspdcl_pdf()), ".png", TSSPDCL_BILL, "service_no"),
        _eval_sale_deed("TN Sale Deed (digital)", deed_pdf(TN_DEED), ".pdf", TN_DEED),
        _eval_sale_deed("KA Sale Deed (digital)", deed_pdf(KA_DEED), ".pdf", KA_DEED),
        _eval_sale_deed("KA Sale Deed (DOCX)", deed_docx(KA_DEED), ".docx", KA_DEED),
        _eval_sale_deed("TN Sale Deed (scanned)", scanned(deed_pdf(TN_DEED), skew=1.0, specks=60), ".pdf", TN_DEED),
        # expected = what each page prints; None where it prints nothing (the title notice names no authority)
        _eval_notice("Gazette Notification", notice_pdf(GAZETTE), {
            "title": "NOTIFICATION", "issuing_authority": "Ministry of Power", "date": "2025-03-05",
            "reference_number": "S.O. 1021(E)", "level": "PUBLIC"}),
        _eval_notice("Title Notice", notice_pdf(TITLE_NOTICE), {
            "title": "PUBLIC NOTICE", "issuing_authority": None, "date": "2026-11-10",
            "reference_number": None, "level": "CONFIDENTIAL"}),
    ]
    pii_metrics = _eval_pii()
    bench = _bench_5page_scan()

    report = {
        "classification": {"correct": clf_ok, "total": len(clf_cases)},
        "extraction": extraction,
        "pii": pii_metrics,
        "benchmark": bench,
    }
    Path("eval/results").mkdir(exist_ok=True)
    Path("eval/results/summary.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
