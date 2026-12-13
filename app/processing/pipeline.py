"""THE document flow, top to bottom. The worker calls `run_pipeline` for each queued document.

    PDF / image:  read text → classify → extract fields (per type) → redact full text → sensitivity → redact the file
    CSV/XLSX/JSON: tables → mask PII columns and cells
    (loop 4 next: LLM gateway after redaction, only on redacted text, by sensitivity)

Each step is a plain function in its own package: reading/, classification/, extraction/, privacy/."""
from collections.abc import Callable

from app.domain.document import Document
from app.processing.classification import classifier
from app.processing.extraction import tables
from app.processing.extraction.electricity_bill import extractor as electricity_bill
from app.processing.extraction.sale_deed import extractor as sale_deed
from app.processing.privacy import document_redaction, pii, sensitivity
from app.processing.reading import reader

# document type → its field extractor: (full text, tokens) → (result part, trace steps). New type = one line here.
EXTRACTORS: dict[str, Callable[[str, pii.Tokens], tuple[dict, list[dict]]]] = {
    "EB_BILL": electricity_bill.extract,
    "SALE_DEED": sale_deed.extract,
}


def run_pipeline(doc: Document, content: bytes) -> tuple[dict, dict[str, str], bytes | None]:
    """Returns (result shown to clients, token → original value for the vault, redacted file or None)."""
    if doc.file_type in tables.STRUCTURED_TYPES:
        # shortcut: no redacted CSV/XLSX file; the masked tables in the result are the redacted copy
        return *tables.process(doc.file_type, content), None
    if doc.file_type == ".pdf" or doc.file_type in reader.IMAGE_TYPES:
        pdf = reader.to_pdf(content, doc.file_type)
        pages, method = reader.read(pdf)                                         # 1. read text
        tokens = pii.Tokens()
        result, originals = process_text([reader.text_of(p) for p in pages], method, tokens)  # 2–5
        redacted, step = document_redaction.redact(pdf, pages, tokens.hidden)    # 6. redact the file itself
        result["processing_trace"].append(step)
        return result, originals, redacted
    return {"file_type": doc.file_type, "size_bytes": len(content)}, {}, None  # DOCX: loop 4


# §4.6 source names. A rule reading a text layer is exact; the same rule on OCR text can misread characters.
SOURCES = {"pdf_text_layer": "deterministic", "ocr": "ocr_rule", "mixed": "ocr_rule"}
CONFIDENCE = {"deterministic": 0.95, "ocr_rule": 0.8}  # heuristic, not a calibrated probability (ASSUMPTIONS)
FAILED_CHECK = 0.5  # a field named in a validation error (units ≠ current − previous …) is doubtful


def confidence(fields: dict | None, method: str, errors: list[str]) -> dict:
    """Per-field confidence + source (§4.6). Missing fields get 0. An LLM-filled field will carry source "llm"."""
    source = SOURCES.get(method, "ocr_rule")
    out = {}
    for name, value in (fields or {}).items():
        score = 0.0 if value in (None, [], "") else CONFIDENCE[source]
        if score and any(name in e for e in errors):
            score = min(score, FAILED_CHECK)
        out[name] = {"confidence": score, "source": source}
    return out


def process_text(pages: list[str], method: str = "pdf_text_layer",
                 tokens: pii.Tokens | None = None) -> tuple[dict, dict[str, str]]:
    """Steps 2–5 on the page texts. Pass `tokens` to read `tokens.hidden` afterwards (what to black out in the file)."""
    tokens = tokens if tokens is not None else pii.Tokens()
    text = "\n".join(pages)
    trace = [{"stage": "extract_text", "method": method, "pages": len(pages), "chars": len(text.strip())}]

    document_type, rule = classifier.classify(text)                              # 2. classify (local rules)
    trace.append({"stage": "classify", "document_type": document_type, "rule": rule})
    result = {"document_type": document_type, "warnings": [] if document_type != "UNKNOWN" else [rule]}

    if extract := EXTRACTORS.get(document_type):                                 # 3. fields for this type
        part, steps = extract(text, tokens)
        result |= part
        trace += steps

    # 4. full text: after the fields, so their tokens are reused ("<PERSON_1>" reads the same everywhere)
    result["redacted_text"], hits = pii.redact_pages(pages, tokens)
    trace.append({"stage": "redact_text", "hits": dict(hits)})

    # 5. how sensitive: from the PII found (fields + full text), not from the type
    result["sensitivity_level"], why = sensitivity.level(tokens.found | set(hits), text, document_type)
    trace.append({"stage": "sensitivity", "level": result["sensitivity_level"], "rule": why})
    result["field_confidence"] = confidence(result.get("extracted_fields"), method, result.get("validation_errors", []))
    result["processing_trace"] = trace
    return result, tokens.originals
