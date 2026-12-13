"""EB bills, value first: find every value in the text (Presidio recognizers, each with a score) → decide which
field each value is, using the label words near it as context → typed + checked → PII fields tokenized.
No LLM: rules are exact, free and keep PII local (REQUIREMENTS §4.3). The label context is the §4.4 context rule."""

import re
from datetime import date, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path

import yaml
from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
from pydantic import BaseModel

from app.processing.stages import pii

TEMPLATES_DIR = Path(__file__).parent.parent / "templates" / "eb_bills"
TOTAL_TOLERANCE = Decimal("1.00")  # boards round the payable amount to the rupee
DATE_FORMATS = ["%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y", "%d/%b/%Y", "%d %b %Y"]  # India writes day first

# Step 1: what a value looks like, whatever its label. Base score = how sure the shape alone is;
# Presidio raises it when a context word (the "decoration": Rs., ₹, kWh…) sits near the value.
VALUE_RECOGNIZERS = [
    PatternRecognizer("AMOUNT", context=["rs", "₹", "inr", "charges", "amount", "payable", "tax", "duty"], patterns=[
        Pattern("decimal", r"(?<![\d.])\d{1,3}(?:,\d{2,3})*\.\d{2}(?![\d.])|(?<![\d.,])\d+\.\d{2}(?![\d.])", 0.5)]),
    PatternRecognizer("DATE_VALUE", patterns=[
        Pattern("day first", r"\b\d{1,2}[-/. ](?:\d{1,2}|[A-Za-z]{3})[-/. ]\d{4}\b", 0.6)]),
    PatternRecognizer("COUNT", context=["reading", "units", "kwh", "consumption", "consumed"], patterns=[
        Pattern("whole number", r"(?<![\d.,/-])\d{1,7}(?![\d.,/-]|[A-Za-z])", 0.3)]),
    PatternRecognizer("SERVICE_NUMBER", context=["consumer", "account", "service", "connection", "rr"], patterns=[
        Pattern("grouped digits", r"\b\d{2,4}(?:-\d{2,4}){2,4}\b", 0.4), Pattern("long digits", r"\b\d{9,13}\b", 0.4)]),
    PatternRecognizer("TARIFF_CODE", context=["tariff", "category"], patterns=[
        Pattern("LT/HT code", r"\b(?:LT|HT|LA|LTIP)[- ]?[0-9IVX][\w-]*(?:[ \t]+[\w-]+)*", 0.4)]),
    PatternRecognizer("ADDRESS_LINE", patterns=[  # text up to a 6-digit pincode, after a ':' or a column gap
        Pattern("ends in pincode", r"(?:(?<=:)|(?<=\s\s))[^:\n]*?[A-Za-z][^:\n]*?\b[1-9]\d{5}\b", 0.5)]),
    # spaCy misses names in padded table cells ("Consumer Name      Anil Kumar"); a name-shaped value still counts,
    # just with a lower score than an NER hit, so the label context has to back it up
    # Its own entity name: registered on the shared engine, a "PERSON" rule would also change CSV cell scans.
    PatternRecognizer("NAME_SHAPE", patterns=[
        Pattern("2-4 capitalised words", r"\b[A-Z][a-z]+(?: [A-Z][a-z]+){1,3}\b", 0.3)]),  # one space: 2+ is a column gap
]

# Step 2: which kind of value each field takes. PERSON comes from spaCy NER (the same engine as every other stage).
FIELD_TYPES = {
    "consumer_number": "SERVICE_NUMBER", "consumer_name": "PERSON", "service_address": "ADDRESS_LINE",
    "tariff_category": "TARIFF_CODE", "bill_date": "DATE_VALUE", "due_date": "DATE_VALUE",
    "billing_period": "DATE_VALUE", "previous_reading": "COUNT", "current_reading": "COUNT", "units_consumed": "COUNT",
    "fixed_charges": "AMOUNT", "energy_charges": "AMOUNT", "taxes": "AMOUNT", "total_amount": "AMOUNT",
}
SAME_LINE, LINE_ABOVE = 1.0, 0.5  # label right before the value beats a label on the line above
PII_FIELDS = {"consumer_number": "ACCOUNT_NUMBER", "consumer_name": "PERSON", "service_address": "LOCATION"}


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


@cache
def templates() -> list[dict]:
    return [yaml.safe_load(p.read_text()) for p in sorted(TEMPLATES_DIR.glob("*.yaml"))]


@cache
def _engine() -> AnalyzerEngine:
    """The shared PII engine (spaCy loaded once) plus the value recognizers. Other stages ask only for their own
    entities, so these extra recognizers never change what they find."""
    engine = pii.analyzer()
    for recognizer in VALUE_RECOGNIZERS:
        engine.registry.add_recognizer(recognizer)
    return engine


def match_template(text: str) -> dict | None:
    lowered = text.lower()
    return next((t for t in templates() if any(k.lower() in lowered for k in t["match_any"])), None)


def find_values(text: str) -> list[dict]:
    """Every typed value in the text with its line number, score and the text before it on its line."""
    entities = [*{r.supported_entities[0] for r in VALUE_RECOGNIZERS}, "PERSON"]
    line_starts = [0] + [m.end() for m in re.finditer("\n", text)]
    values = []
    for hit in _engine().analyze(text, language="en", entities=entities):
        line = next(i for i in range(len(line_starts) - 1, -1, -1) if line_starts[i] <= hit.start)
        found = text[hit.start:hit.end].split("\n")[0]  # a value never runs onto the next line
        kind = "PERSON" if hit.entity_type == "NAME_SHAPE" else hit.entity_type  # NER or name shape: both a person
        values.append({"type": kind, "text": found.strip(), "score": hit.score,
                       "line": line, "start": hit.start, "before": text[line_starts[line]:hit.start]})
    return values


def _label_score(labels: list[str], value: dict, lines: list[str]) -> float:
    """Same line: the label anywhere before the value. Line above: only a label that ends its line
    ("Fixed Charges:" alone), i.e. its value really sits below it, not a label with its own value."""
    def has(segment: str, at_end: bool = False) -> bool:
        tail = r"\s*:?\s*$" if at_end else r"(?!\w)"
        return any(re.search(rf"(?<!\w){re.escape(lab)}{tail}", segment, re.I) for lab in labels)

    if has(value["before"]):
        return SAME_LINE
    above = lines[value["line"] - 1] if value["line"] > 0 else ""
    return LINE_ABOVE if has(above, at_end=True) else 0.0


def assign_fields(text: str, template: dict) -> dict[str, list[dict]]:
    """Each field takes the best-scoring value of its type that carries its label; each value is used once.
    A value with no label of the field nearby is never taken: '1756.00' is an amount, but not yet *which* amount."""
    lines = text.split("\n")
    pairs = []
    for value in find_values(text):
        for field, labels in template["labels"].items():
            if FIELD_TYPES[field] == value["type"] and (label := _label_score(labels, value, lines)):
                pairs.append((label + value["score"], field, value))
    taken, used = {}, set()
    for score, field, value in sorted(pairs, key=lambda p: -p[0]):
        if value["start"] in used:
            continue
        if field == "billing_period":  # two dates on the period's line: start and end
            if len(taken.get(field, [])) < 2 and all(v["line"] == value["line"] for v in taken.get(field, [])):
                taken.setdefault(field, []).append(value)
                used.add(value["start"])
        elif field not in taken:
            taken[field] = [value]
            used.add(value["start"])
    return taken


def _date(raw: str) -> date | None:
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            pass
    return None


def extract_fields(text: str, template: dict) -> tuple[dict, list[str]]:
    """Assigned values → typed values. Returns (values, warnings). Warnings never quote the text: it may be PII."""
    values, warnings = {}, []
    for field, found in assign_fields(text, template).items():
        raw = [v["text"] for v in sorted(found, key=lambda v: v["start"])]
        if field == "billing_period":
            if len(raw) == 2:
                values["billing_period_start"], values["billing_period_end"] = _date(raw[0]), _date(raw[1])
        elif FIELD_TYPES[field] == "DATE_VALUE":
            values[field] = _date(raw[0])
        elif FIELD_TYPES[field] in ("AMOUNT", "COUNT"):
            values[field] = Decimal(raw[0].replace(",", ""))
        else:
            values[field] = raw[0]
    for field in template["labels"]:
        keys = ("billing_period_start", "billing_period_end") if field == "billing_period" else (field,)
        if any(values.get(k) is None for k in keys):  # "is None": a tax of 0.00 is a real value
            warnings.append(f"{field}: not found")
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
    trace.append({"stage": "extract_fields", "method": "value first (Presidio recognizers) + label context",
                  "llm_used": False, "found": sum(v is not None for v in values.values()),
                  "of": len(EbBill.model_fields) - 2})  # minus board_name and state, which come from the template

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
