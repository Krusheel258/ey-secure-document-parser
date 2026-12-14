"""THE document flow, top to bottom. The worker calls `run_pipeline` for each queued document.

    PDF / image:  read text → classify → extract fields (per type) → redact full text → sensitivity → redact the file
    CSV/XLSX/JSON: tables → mask PII columns and cells
    then, only where rules can't (a notice's summary, bill fields the rules missed): the LLM gateway, which
    decides by sensitivity_level what text may go (raw / redacted / nothing) and scans it before it leaves

Each step is a plain function in its own package: reading/, classification/, extraction/, privacy/."""
from collections.abc import Callable

from app.domain.document import Document, DocumentType, SensitivityLevel
from app.processing.classification import classifier
from app.processing.classification.model import DocumentContext, Layout
from app.processing.extraction import tables
from app.processing.extraction.electricity_bill import extractor as electricity_bill
from app.processing.extraction.public_notice import extractor as public_notice
from app.processing.extraction.sale_deed import extractor as sale_deed
from app.processing.llm.gateway import LlmGateway, load_step
from app.processing.llm.providers.mock import MockProvider
from app.processing.llm.schemas import EbBillFill
from app.processing.privacy import document_redaction, pii, sensitivity
from app.processing.reading import reader

# document type → its field extractor: (full text, tokens) → (result part, trace steps). New type = one line here.
EXTRACTORS: dict[DocumentType, Callable[[str, pii.Tokens], tuple[dict, list[dict]]]] = {
    DocumentType.EB_BILL: electricity_bill.extract,
    DocumentType.SALE_DEED: sale_deed.extract,
    DocumentType.PUBLIC_NOTICE: public_notice.extract,
}


def run_pipeline(doc: Document, content: bytes, gateway: LlmGateway | None = None,
                 ) -> tuple[dict, dict[str, str], bytes | None]:
    """Returns (result shown to clients, token → original value for the vault, redacted file or None)."""
    if doc.file_type in tables.STRUCTURED_TYPES:
        # shortcut: no redacted CSV/XLSX file; the masked tables in the result are the redacted copy
        return *tables.process(doc.file_type, content), None
    if doc.file_type in (".pdf", ".docx") or doc.file_type in reader.IMAGE_TYPES:
        pdf = reader.to_pdf(content, doc.file_type)
        pages, method = reader.read(pdf)                                         # 1. read text
        tokens = pii.Tokens()
        result, originals = process_text([reader.text_of(p) for p in pages], method, tokens, doc.id, gateway,
                                         Layout.of(pages))                       # 2–6
        redacted, step = document_redaction.redact(pdf, pages, tokens.hidden)    # 6. redact the file itself
        result["processing_trace"].append(step)
        return result, originals, redacted
    raise ValueError(f"no reader for {doc.file_type}")  # the API's allow-list makes this unreachable


# Source names from brief §4.6. A rule reading a text layer is exact; the same rule on OCR text can misread characters.
SOURCES = {"pdf_text_layer": "deterministic", "ocr": "ocr_rule", "mixed": "ocr_rule"}
CONFIDENCE = {"deterministic": 0.95, "ocr_rule": 0.8}  # heuristic, not a calibrated probability
FAILED_CHECK = 0.5  # a field named in a validation error (units ≠ current − previous …) is doubtful


def confidence(fields: dict | None, method: str, errors: list[str]) -> dict:
    """Per-field confidence + source (brief §4.6). Missing fields get 0. An LLM-filled field will carry source "llm"."""
    source = SOURCES.get(method, "ocr_rule")
    out = {}
    for name, value in (fields or {}).items():
        score = 0.0 if value in (None, [], "") else CONFIDENCE[source]
        if score and any(name in e for e in errors):
            score = min(score, FAILED_CHECK)
        out[name] = {"confidence": score, "source": source}
    return out


# document type → the LLM step that helps it. SALE_DEED has none: it is RESTRICTED (no external LLM).
LLM_STEPS = {DocumentType.PUBLIC_NOTICE: "notice-summary", DocumentType.EB_BILL: "eb-bill-fill"}
LLM_CONFIDENCE = 0.7  # a model's reading: checked against a schema, not against the page


def llm_assist(result: dict, raw_text: str, doc_id: str, gateway: LlmGateway, trace: list[dict]) -> set[str]:
    """Asks the LLM only for what rules left empty. Returns the fields it filled (their source becomes "llm")."""
    fields, name = result.get("extracted_fields"), LLM_STEPS.get(result["document_type"])
    if not name or not fields:
        return set()
    variables = {}
    if name == "eb-bill-fill":
        missing = [k for k in EbBillFill.model_fields if fields.get(k) is None]
        if not missing:
            trace.append({"stage": "llm", "step": name, "outcome": "not_needed", "llm_used": False})
            return set()
        variables["fields"] = ", ".join(missing)
    reply, step_trace = gateway.run(load_step(name), doc_id, SensitivityLevel(result["sensitivity_level"]),
                                    "\n".join(result["redacted_text"]), raw_text=raw_text, **variables)
    trace.append(step_trace)
    filled = set()
    for key, value in (reply.model_dump(mode="json") if reply else {}).items():
        key = "date" if key == "notice_date" else key
        if key in fields and fields[key] is None and value is not None:  # rules win; the LLM only fills gaps
            fields[key] = value
            filled.add(key)
    return filled


def process_text(pages: list[str], method: str = "pdf_text_layer", tokens: pii.Tokens | None = None,
                 doc_id: str = "-", gateway: LlmGateway | None = None,
                 layout: Layout | None = None) -> tuple[dict, dict[str, str]]:
    """Steps 2–5 on the page texts. Pass `tokens` to read `tokens.hidden` afterwards (what to black out in the file)."""
    tokens = tokens if tokens is not None else pii.Tokens()
    text = "\n".join(pages)
    trace = [{"stage": "extract_text", "method": method, "pages": len(pages), "chars": len(text.strip())}]

    ctx = DocumentContext(text, len(pages), method, layout)
    classified = classifier.default_pipeline().classify(ctx)                    # 2. classify (local stages)
    document_type = classified.label
    trace.append({"stage": "classify", **classified.summary()})
    result = {"document_type": document_type,
              "warnings": [] if document_type != DocumentType.UNKNOWN else [classified.reason]}

    if extract := EXTRACTORS.get(document_type):                                 # 3. fields for this type
        part, steps = extract(text, tokens)
        result |= part
        trace += steps

    # 4. full text: after the fields, so their tokens are reused ("<PERSON_1>" reads the same everywhere)
    result["redacted_text"], hits = pii.redact_pages(pages, tokens)
    if "extracted_fields" in result:  # fields are cut from the raw text: redact them too, whatever the extractor did
        result["extracted_fields"] = pii.redact_strings(result["extracted_fields"], tokens, hits)
        # a value only the field pass found must not stay readable in the full text
        result["redacted_text"] = [pii.replace_known(page, tokens) for page in result["redacted_text"]]
    trace.append({"stage": "redact_text", "hits": dict(hits)})

    # 5. how sensitive: from the PII found (fields + full text), not from the type
    result["sensitivity_level"], why = sensitivity.level(tokens.found | set(hits), text, document_type)
    trace.append({"stage": "sensitivity", "level": result["sensitivity_level"], "rule": why})
    result = pii.apply_level(result, tokens, result["sensitivity_level"])        # 5b. the level's redaction rules

    filled = llm_assist(result, text, doc_id, gateway or LlmGateway(MockProvider()), trace)  # 6. LLM, by policy
    # an amount the LLM filled is checked like one we read
    if filled and result["document_type"] == DocumentType.EB_BILL:
        bill = electricity_bill.EbBill.model_validate(result["extracted_fields"])
        result["validation_errors"] = electricity_bill.check(bill)[0]
    result["field_confidence"] = confidence(result.get("extracted_fields"), method, result.get("validation_errors", []))
    for name in filled:
        result["field_confidence"][name] = {"confidence": LLM_CONFIDENCE, "source": "llm"}
    result["processing_trace"] = trace
    return result, tokens.originals
