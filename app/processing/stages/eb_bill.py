"""EB bills: text → which board (template) → fields by label → typed + checked → PII fields tokenized.
No LLM: each board prints fixed labels, so rules are exact, free and keep PII local (REQUIREMENTS §4.3).
Reading the value after a known label ("Consumer No.: …") is also the context-rule detector of §4.4."""

import re
from datetime import date, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path

import yaml
from pydantic import BaseModel

from app.processing.stages import pii

TEMPLATES_DIR = Path(__file__).parent.parent / "templates" / "eb_bills"
TOTAL_TOLERANCE = Decimal("1.00")  # boards round the payable amount to the rupee
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")  # "Rs. 2,153.84" → 2,153.84
PERIOD_SPLIT = re.compile(r"\s+(?:to|-|–)\s+", re.I)  # "15-10-2026 to 14-11-2026", "01/09/2026 - 31/10/2026"


class EbBill(BaseModel):
    """The validated output (REQUIREMENTS §4.3 minimum fields). None = not found on the bill."""

    board_name: str
    state: str
    consumer_number: str | None = None  # token
    consumer_name: str | None = None  # token
    service_address: str | None = None  # token
    billing_period_start: date | None = None
    billing_period_end: date | None = None
    bill_date: date | None = None
    due_date: date | None = None
    units_consumed: Decimal | None = None  # kWh
    previous_reading: Decimal | None = None
    current_reading: Decimal | None = None
    tariff_category: str | None = None
    fixed_charges: Decimal | None = None
    energy_charges: Decimal | None = None
    taxes: Decimal | None = None
    total_amount: Decimal | None = None


PII_FIELDS = {"consumer_number": "ACCOUNT_NUMBER", "consumer_name": "PERSON", "service_address": "LOCATION"}
TEXT_FIELDS = {"tariff_category", *PII_FIELDS}
DATE_FIELDS = {"bill_date", "due_date"}


@cache
def templates() -> list[dict]:
    return [yaml.safe_load(p.read_text()) for p in sorted(TEMPLATES_DIR.glob("*.yaml"))]


def match_template(text: str) -> dict | None:
    lowered = text.lower()
    return next((t for t in templates() if any(k.lower() in lowered for k in t["match_any"])), None)


def find_label(lines: list[str], labels: list[str]) -> str | None:
    """The value after a label at the start of a line: 'Label: value', 'Label    value' (table), or the next line."""
    for label in sorted(labels, key=len, reverse=True):  # "Net Amount Payable" before "Net Amount"
        pattern = re.compile(rf"^{re.escape(label)}(?:\s*:|\s{{2,}}|$)\s*(.*)$", re.I)
        for i, line in enumerate(lines):
            if m := pattern.match(line):
                return m[1].strip() or (lines[i + 1] if i + 1 < len(lines) else None)
    return None


def _date(raw: str, formats: list[str]) -> date | None:
    for fmt in formats:
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            pass
    return None


def _number(raw: str) -> Decimal | None:
    m = NUMBER.search(raw)
    return Decimal(m[0].replace(",", "")) if m else None


def extract_fields(text: str, template: dict) -> tuple[dict, list[str]]:
    """Raw strings → typed values. Returns (values, warnings for fields missing or unreadable)."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    formats = template["date_formats"]
    values, warnings = {}, []
    for field, labels in template["labels"].items():
        raw = find_label(lines, labels)
        if raw is None:
            warnings.append(f"{field}: not found")
            continue
        if field == "billing_period":
            parts = PERIOD_SPLIT.split(raw)
            start, end = (_date(parts[0], formats), _date(parts[1], formats)) if len(parts) == 2 else (None, None)
            values["billing_period_start"], values["billing_period_end"] = start, end
            parsed = (start and end) or None
        elif field in TEXT_FIELDS:
            values[field] = parsed = raw
        else:
            values[field] = parsed = _date(raw, formats) if field in DATE_FIELDS else _number(raw)
        if parsed is None:  # not "if not parsed": a tax of 0.00 is a real value
            warnings.append(f"{field}: could not read '{raw}'" if field not in PII_FIELDS else f"{field}: unreadable")
    return values, warnings


def check(bill: EbBill) -> tuple[list[str], list[str]]:
    """The bill's own arithmetic and dates. Returns (validation_errors, warnings)."""
    errors, warnings = [], []
    if None not in (bill.previous_reading, bill.current_reading, bill.units_consumed):
        if bill.current_reading - bill.previous_reading != bill.units_consumed:
            errors.append(f"units_consumed {bill.units_consumed} ≠ current − previous reading "
                          f"({bill.current_reading - bill.previous_reading})")
    parts = (bill.fixed_charges, bill.energy_charges, bill.taxes)
    if None not in (*parts, bill.total_amount) and abs(sum(parts) - bill.total_amount) > TOTAL_TOLERANCE:
        errors.append(f"total_amount {bill.total_amount} ≠ fixed + energy + taxes ({sum(parts)})")
    if bill.bill_date and bill.due_date and bill.due_date < bill.bill_date:
        warnings.append("due_date is before bill_date")
    if bill.billing_period_start and bill.billing_period_end and bill.billing_period_end < bill.billing_period_start:
        warnings.append("billing period ends before it starts")
    return errors, warnings


def process(pages: list[str]) -> tuple[dict, dict[str, str]]:
    """Returns (result with tokens, token → original for the vault)."""
    text = "\n".join(pages)
    trace = [{"stage": "extract_text", "method": "pdf_text_layer", "pages": len(pages), "chars": len(text.strip())}]
    template = match_template(text)
    if template is None:
        # shortcut: only EB bills are recognised; sale deeds and public notices get their classifier in loop 4
        reason = "no text layer (scanned? OCR comes in loop 3)" if not text.strip() else "no EB bill template matched"
        trace.append({"stage": "classify", "document_type": "UNKNOWN", "rule": reason})
        # unknown content may hold anything: treat it as confidential until we know (fail safe)
        return {"document_type": "UNKNOWN", "sensitivity": "CONFIDENTIAL", "warnings": [reason],
                "processing_trace": trace}, {}
    trace.append({"stage": "classify", "document_type": "EB_BILL", "board": template["board"],
                  "rule": "board name found in text", "sensitivity": "CONFIDENTIAL"})

    values, warnings = extract_fields(text, template)
    trace.append({"stage": "extract_fields", "method": "template_rules", "llm_used": False,
                  "found": sum(v is not None for v in values.values()), "of": len(EbBill.model_fields) - 2})

    tokens = pii.Tokens()
    counts = {}
    for field, entity in PII_FIELDS.items():
        if values.get(field):
            values[field] = tokens(entity, values[field])
            counts[entity] = counts.get(entity, 0) + 1
    trace.append({"stage": "tokenize", "tokens": len(tokens.originals)})

    bill = EbBill(board_name=template["board"], state=template["state"], **values)
    errors, date_warnings = check(bill)
    trace.append({"stage": "validate", "errors": len(errors)})
    result = {"document_type": "EB_BILL", "sensitivity": "CONFIDENTIAL", "fields": bill.model_dump(mode="json"),
              "validation_errors": errors, "warnings": warnings + date_warnings,
              "redaction_counts": counts, "processing_trace": trace}
    return result, tokens.originals
