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
        Pattern("decimal", r"(?<![\d.])-?\d{1,3}(?:,\d{2,3})*\.\d{2}(?![\d.])|(?<![\d.,])-?\d+\.\d{2}(?![\d.])", 0.5)]),
    PatternRecognizer("DATE_VALUE", patterns=[
        Pattern("day first", r"\b\d{1,2}[-/. ](?:\d{1,2}|[A-Za-z]{3})[-/. ]\d{4}\b", 0.6)]),
    PatternRecognizer("COUNT", context=["reading", "units", "kwh", "consumption", "consumed"], patterns=[
        Pattern("whole number", r"(?<![\d.,/-])\d{1,7}(?![\d.,/-]|[A-Za-z])", 0.3)]),
    PatternRecognizer("SERVICE_NUMBER", context=["consumer", "account", "service", "connection", "rr"], patterns=[
        Pattern("grouped digits", r"\b\d{2,4}(?:-\d{2,4}){2,4}\b", 0.4), Pattern("long digits", r"\b\d{9,13}\b", 0.4)]),
    PatternRecognizer("TARIFF_CODE", context=["tariff", "category"], patterns=[
        Pattern("LT/HT code", r"\b(?:LT|HT|LA|LTIP)[- ]?[0-9IVX][\w()-]*(?: [\w()-]+)*", 0.4)]),
    PatternRecognizer("ADDRESS_LINE", patterns=[  # text up to a 6-digit pincode, after a ':' or a column gap
        # no ":" and no column gap (2+ spaces) inside, so it never swallows the label in front of it
        Pattern("ends in pincode", r"(?:(?<=:)|(?<=\s\s))(?:(?! {2})[^:\n])*?[A-Za-z](?:(?! {2})[^:\n])*?\b[1-9]\d{5}\b",
                0.5)]),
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
LOOK_UP_LINES = 3  # how far up a column label may sit above its value
SAME_LINE, LINE_ABOVE = 1.0, 0.5  # label right before the value beats a label above it in the same column
BOUNDARY_TYPES = {"AMOUNT", "DATE_VALUE", "COUNT", "SERVICE_NUMBER"}  # a same-line label is searched after these
PERIOD_JOIN = re.compile(r"^\s*(?:to|-|–|—)?\s*$", re.I)  # "15-10-2026 to 14-11-2026"; OCR may drop the dash
# A leftover amount whose label has one of these words is a charge line: surcharges, FAC, rebates, arrears…
CHARGE_WORDS = re.compile(r"charge|duty|adjustment|\bfac\b|rebate|discount|cess|rent|wheeling|arrear|outstanding|"
                          r"interest|subsidy", re.I)
RATE_TAIL = re.compile(r"(?:@|\bof|\bper|/)\s*$", re.I)
MAX_CHARGE_LABEL = 40
SUBTOTAL_WORDS = re.compile(r"\b(?:total|net|payable)\b", re.I)  # "Total Current Charges" sums the parts: not one more
CREDIT_WORDS = re.compile(r"rebate|discount|subsidy", re.I)  # printed without a minus but taken off the bill
PII_FIELDS = {"consumer_number": "ACCOUNT_NUMBER", "consumer_name": "PERSON", "service_address": "LOCATION"}


class OtherCharge(BaseModel):
    label: str
    amount: Decimal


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
    other_charges: list[OtherCharge] = []  # every other charge line on the bill, so the total still balances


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
    values, boundary = [], {}  # boundary: line → where the last typed value on it ended
    for hit in sorted(_engine().analyze(text, language="en", entities=entities), key=lambda h: h.start):
        line = next(i for i in range(len(line_starts) - 1, -1, -1) if line_starts[i] <= hit.start)
        found = text[hit.start:hit.end].split("\n")[0]  # a value never runs onto the next line
        start = hit.start + len(found) - len(found.lstrip())
        kind = "PERSON" if hit.entity_type == "NAME_SHAPE" else hit.entity_type  # NER or name shape: both a person
        # same-line label = text after the previous value: in "Bill Date: X  Due Date: Y", Y's label is only "Due Date"
        before = text[max(line_starts[line], boundary.get(line, 0)):start]
        values.append({"type": kind, "text": found.strip(), "score": hit.score, "line": line, "start": start,
                       "end": start + len(found.strip()), "col": start - line_starts[line], "before": before})
        if kind in BOUNDARY_TYPES:
            boundary[line] = start + len(found.strip())
    return values


def _label_score(labels: list[str], value: dict, lines: list[str]) -> float:
    """Same line: the label between the previous value and this one. Line above: a label in the same columns
    (grid layouts: "BILL DATE" printed over "05-12-2026"); a label elsewhere on that line belongs to another value."""
    pattern = re.compile("|".join(rf"(?<!\w){re.escape(lab)}(?!\w)" for lab in labels), re.I)
    if pattern.search(value["before"]):
        return SAME_LINE
    left, right = value["col"], value["col"] + len(value["text"])
    # the nearest line above with text in these columns: other columns' rows (a name, an address) may sit between
    for above in reversed(lines[max(0, value["line"] - LOOK_UP_LINES):value["line"]]):
        if above[left:right].strip():
            return LINE_ABOVE if any(m.start() < right and left < m.end() for m in pattern.finditer(above)) else 0.0
    return 0.0


def assign_fields(text: str, template: dict) -> tuple[dict[str, list[dict]], list[dict]]:
    """Each field takes the best-scoring value of its type that carries its label; each value is used once.
    A value with no label of the field nearby is never taken: '1756.00' is an amount, but not yet *which* amount.
    Returns (field → its values, every value found)."""
    lines = text.split("\n")
    values = find_values(text)
    pairs = []
    for value in values:
        for field, labels in template["labels"].items():
            if FIELD_TYPES[field] == value["type"] and (label := _label_score(labels, value, lines)):
                pairs.append((label + value["score"], field, value))
    taken, used = {}, set()
    for score, field, value in sorted(pairs, key=lambda p: -p[0]):
        if value["start"] in used:
            continue
        if field not in taken:
            taken[field] = [value]
            used.add(value["start"])
    if len(period := taken.get("billing_period", [])) == 1:  # the end date follows the start date: "X to Y"
        start = period[0]
        end = next((v for v in values if v["type"] == "DATE_VALUE" and v["line"] == start["line"]
                    and v["start"] > start["end"] and PERIOD_JOIN.match(text[start["end"]:v["start"]])), None)
        if end:
            period.append(end)
            used.add(end["start"])
    return taken, [v for v in values if v["start"] not in used]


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
    taken, leftover = assign_fields(text, template)
    for field, found in taken.items():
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
    values["other_charges"] = other_charges(leftover)
    return values, warnings


def other_charges(leftover: list[dict]) -> list[dict]:
    """Amounts no field took whose own label is a charge (FAC, surcharge, rebate…). The label is only the text
    just before the amount (after the last column gap), never the rest of the line, so no name or address leaks."""
    charges = []
    for value in leftover:
        if value["type"] != "AMOUNT":
            continue
        before = re.sub(r"[:₹]|\bRs\.?|\bINR\b", "", value["before"]).strip()  # currency first, then the last cell
        label = re.split(r"\s{2,}", before)[-1]
        # "FAC @ 0.50" is a rate and "discount of 0.25" a percentage, not amounts; a 40+ char "label" is a sentence
        if (CHARGE_WORDS.search(label) and len(label) <= MAX_CHARGE_LABEL and not RATE_TAIL.search(label)
                and not SUBTOTAL_WORDS.search(label)):
            amount = Decimal(value["text"].replace(",", ""))
            charges.append({"label": label, "amount": -abs(amount) if CREDIT_WORDS.search(label) else amount})
    return charges


def check(bill: EbBill) -> tuple[list[str], list[str]]:
    """The bill's own arithmetic and dates. Returns (validation_errors, warnings)."""
    errors, warnings = [], []
    if None not in (bill.previous_reading, bill.current_reading, bill.units_consumed):
        if bill.current_reading - bill.previous_reading != bill.units_consumed:
            errors.append(f"units_consumed {bill.units_consumed} ≠ current − previous reading "
                          f"({bill.current_reading - bill.previous_reading})")
    parts = (bill.fixed_charges, bill.energy_charges, bill.taxes)
    if None not in (*parts, bill.total_amount):
        expected = sum(parts) + sum(c.amount for c in bill.other_charges)
        if abs(expected - bill.total_amount) > TOTAL_TOLERANCE:
            errors.append(f"total_amount {bill.total_amount} ≠ fixed + energy + taxes + other charges ({expected})")
    if bill.bill_date and bill.due_date and bill.due_date < bill.bill_date:
        warnings.append("due_date is before bill_date")
    if bill.billing_period_start and bill.billing_period_end and bill.billing_period_end < bill.billing_period_start:
        warnings.append("billing period ends before it starts")
    return errors, warnings


def process(pages: list[str], method: str = "pdf_text_layer",
            tokens: pii.Tokens | None = None) -> tuple[dict, dict[str, str]]:
    """Returns (result with tokens, token → original for the vault). Pass `tokens` to read `tokens.hidden`
    afterwards (what to black out in the document itself)."""
    tokens = tokens if tokens is not None else pii.Tokens()
    text = "\n".join(pages)
    trace = [{"stage": "extract_text", "method": method, "pages": len(pages), "chars": len(text.strip())}]
    template = match_template(text)
    if template is None:
        # shortcut: only EB bills are recognised; sale deeds and public notices get their classifier in loop 4
        reason = "no text found, even with OCR" if not text.strip() else "no EB bill template matched"
        trace.append({"stage": "classify", "document_type": "UNKNOWN", "rule": reason})
        # unknown content may hold anything: treat it as confidential until we know (fail safe)
        redacted, hits = pii.redact_pages(pages, tokens)
        trace.append({"stage": "redact_text", "hits": dict(hits)})
        return {"document_type": "UNKNOWN", "sensitivity": "CONFIDENTIAL", "warnings": [reason],
                "redacted_text": redacted, "processing_trace": trace}, tokens.originals
    trace.append({"stage": "classify", "document_type": "EB_BILL", "board": template["board"],
                  "rule": "board name found in text", "sensitivity": "CONFIDENTIAL"})

    values, warnings = extract_fields(text, template)
    trace.append({"stage": "extract_fields", "method": "value first (Presidio recognizers) + label context",
                  "llm_used": False, "found": sum(v is not None for k, v in values.items() if k != "other_charges"),
                  "of": len(EbBill.model_fields) - 3,  # minus board_name, state (template) and other_charges
                  "other_charges": len(values["other_charges"])})

    counts = {}
    for field, entity in PII_FIELDS.items():
        if values.get(field):
            values[field] = tokens(entity, values[field])
            counts[entity] = counts.get(entity, 0) + 1
    redacted, hits = pii.redact_pages(pages, tokens)  # after the fields: their tokens are reused in the text
    trace.append({"stage": "tokenize", "tokens": len(tokens.originals)})
    trace.append({"stage": "redact_text", "hits": dict(hits)})

    bill = EbBill(board_name=template["board"], state=template["state"], **values)
    errors, date_warnings = check(bill)
    trace.append({"stage": "validate", "errors": len(errors)})
    result = {"document_type": "EB_BILL", "sensitivity": "CONFIDENTIAL", "fields": bill.model_dump(mode="json"),
              "validation_errors": errors, "warnings": warnings + date_warnings,
              "redaction_counts": counts, "redacted_text": redacted, "processing_trace": trace}
    return result, tokens.originals
