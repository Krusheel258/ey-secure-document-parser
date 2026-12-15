"""End-to-end document processing flow orchestrated by background workers."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from app.domain.document import Document, DocumentType, SensitivityLevel
from app.processing.classification import classifier
from app.processing.classification.model import DocumentContext, Layout
from app.processing.extraction import tables
from app.processing.extraction.electricity_bill import extractor as electricity_bill
from app.processing.extraction.public_notice import extractor as public_notice
from app.processing.extraction.sale_deed import extractor as sale_deed
from app.processing.llm.gateway import LlmGateway
from app.processing.llm.providers.mock import MockProvider
from app.processing.llm.steps import load_step
from app.processing.models import FieldConfidence, ProcessingResult
from app.processing.privacy import document_redaction, pii, sensitivity
from app.processing.reading import reader


@dataclass(frozen=True)
class TypeSpec:
    """Declarative per-document-type wiring: extraction, optional LLM gap-fill, and post-LLM validation."""
    extract: Callable[[str, pii.Tokens], tuple[dict, list[dict]]]
    llm_step: str | None = None
    fill_missing_only: bool = False
    field_map: dict[str, str] = field(default_factory=dict)
    revalidate: Callable[[dict], list[str]] | None = None


def _revalidate_eb_bill(fields: dict) -> list[str]:
    return electricity_bill.check(electricity_bill.EbBill.model_validate(fields))[0]


# New document type = one entry here + its classification/types/<type>.yaml + DocumentType enum value.
TYPES: dict[DocumentType, TypeSpec] = {
    DocumentType.EB_BILL: TypeSpec(
        extract=electricity_bill.extract,
        llm_step="eb-bill-fill",
        fill_missing_only=True,
        revalidate=_revalidate_eb_bill,
    ),
    DocumentType.SALE_DEED: TypeSpec(extract=sale_deed.extract),
    DocumentType.PUBLIC_NOTICE: TypeSpec(
        extract=public_notice.extract,
        llm_step="notice-summary",
        field_map={"notice_date": "date"},
    ),
}
EXTRACTORS: dict[DocumentType, Callable[[str, pii.Tokens], tuple[dict, list[dict]]]] = {
    doc_type: spec.extract for doc_type, spec in TYPES.items()
}


def run_pipeline(
    doc: Document,
    content: bytes,
    gateway: LlmGateway | None = None,
    max_inline_rows: int = tables.MAX_INLINE_ROWS,
) -> tuple[dict, dict[str, str], bytes | None]:
    """Process raw document bytes through reading, extraction, redaction, and optional LLM assist."""
    if doc.file_type in tables.STRUCTURED_TYPES:
        return *tables.process(doc.file_type, content, max_inline_rows=max_inline_rows), None
    if doc.file_type in (".pdf", ".docx") or doc.file_type in reader.IMAGE_TYPES:
        pdf = reader.to_pdf(content, doc.file_type)
        pages, method = reader.read(pdf)                                         # 1. read text
        tokens = pii.Tokens()
        result, originals = process_text([reader.text_of(p) for p in pages], method, tokens, doc.id, gateway,
                                         Layout.of(pages))                       # 2–6
        if result["document_type"] == DocumentType.UNKNOWN:
            step, redacted = {"stage": "redact_document", "produced": False, "reason": "unknown_type"}, None
        elif sensitivity.missing_expected(tokens.found | set(result["redaction_counts"]), result["document_type"]):
            step, redacted = {"stage": "redact_document", "produced": False, "reason": "expected_pii_missing"}, None
        else:
            redacted, step = document_redaction.redact(pdf, pages, tokens.hidden)  # 6. redact the file itself
        result["processing_trace"].append(step)
        return result, originals, redacted
    raise ValueError(f"no reader for {doc.file_type}")


SOURCES = {"pdf_text_layer": "deterministic", "ocr": "ocr_rule", "mixed": "ocr_rule"}
CONFIDENCE = {"deterministic": 0.95, "ocr_rule": 0.8}  # heuristic, not a calibrated probability
FAILED_CHECK = 0.5  # a field named in a validation error is doubtful


def confidence(fields: dict | None, method: str, errors: list[str]) -> dict[str, FieldConfidence]:
    """Assign per-field confidence scores and provenance based on read method and validation errors."""
    source = SOURCES.get(method, "ocr_rule")
    out: dict[str, FieldConfidence] = {}
    for name, value in (fields or {}).items():
        score = 0.0 if value in (None, [], "") else CONFIDENCE[source]
        if score and any(name in e for e in errors):
            score = min(score, FAILED_CHECK)
        out[name] = FieldConfidence(confidence=score, source=source)
    return out


LLM_CONFIDENCE = 0.7  # a model's reading: checked against a schema, not against the page


def llm_assist(spec: TypeSpec | None, fields: dict | None, redacted_text: list[str], raw_text: str,
               sensitivity_level: SensitivityLevel, doc_id: str, gateway: LlmGateway,
               trace: list[dict]) -> set[str]:
    """Invoke the configured LLM step to populate missing fields without overwriting rule outputs."""
    if spec is None or not spec.llm_step or not fields:
        return set()
    step = load_step(spec.llm_step)
    variables: dict[str, str] = {}
    if spec.fill_missing_only:
        missing = [k for k in step.schema.model_fields if fields.get(spec.field_map.get(k, k)) is None]
        if not missing:
            trace.append({"stage": "llm", "step": spec.llm_step, "outcome": "not_needed", "llm_used": False})
            return set()
        variables["fields"] = ", ".join(missing)
    reply, step_trace = gateway.run(step, doc_id, sensitivity_level,
                                    "\n".join(redacted_text), raw_text=raw_text, **variables)
    trace.append(step_trace)
    filled = set()
    for key, value in (reply.model_dump(mode="json") if reply else {}).items():
        target = spec.field_map.get(key, key)
        if target in fields and fields[target] is None and value is not None:  # rules win; LLM only fills gaps
            fields[target] = value
            filled.add(target)
    return filled


def process_text(pages: list[str], method: str = "pdf_text_layer", tokens: pii.Tokens | None = None,
                 doc_id: str = "-", gateway: LlmGateway | None = None,
                 layout: Layout | None = None) -> tuple[dict, dict[str, str]]:
    """Run classification, field extraction, PII redaction, sensitivity scoring, and LLM assist on text pages."""
    tokens = tokens if tokens is not None else pii.Tokens()
    text = "\n".join(pages)
    trace: list[dict] = [{"stage": "extract_text", "method": method, "pages": len(pages), "chars": len(text.strip())}]

    ctx = DocumentContext(text, len(pages), method, layout)
    classified = classifier.default_pipeline().classify(ctx)                    # 2. classify (local stages)
    document_type = classified.label
    trace.append({"stage": "classify", **classified.summary()})

    spec = TYPES.get(document_type)
    extracted_fields: dict | None = None
    validation_errors: list[str] = []
    warnings: list[str] = [] if document_type != DocumentType.UNKNOWN else [classified.reason]
    redaction_counts: Counter[str] = Counter()

    if spec is not None:                                                        # 3. fields for this type
        part, steps = spec.extract(text, tokens)
        extracted_fields = part.get("extracted_fields")
        validation_errors = list(part.get("validation_errors", []))
        warnings.extend(part.get("warnings", []))
        redaction_counts.update(part.get("redaction_counts", {}))
        trace += steps

    # 4. full text: after the fields, so their tokens are reused ("<PERSON_1>" reads the same everywhere)
    redacted_text, hits = pii.redact_pages(pages, tokens)
    redaction_counts.update(hits)
    if extracted_fields is not None:  # fields are cut from raw text: redact them at the exit too
        field_hits: Counter[str] = Counter()
        extracted_fields = pii.redact_strings(extracted_fields, tokens, field_hits)
        redaction_counts.update(field_hits)
        redacted_text = [pii.replace_known(page, tokens) for page in redacted_text]
    trace.append({"stage": "redact_text", "hits": dict(hits)})

    # 5. how sensitive: from the PII found (fields + full text) plus the type's expected floor
    sensitivity_level, why = sensitivity.level(tokens.found | set(redaction_counts), text, document_type)
    trace.append({"stage": "sensitivity", "level": sensitivity_level, "rule": why})

    staged = {"extracted_fields": extracted_fields, "redacted_text": redacted_text}
    staged = pii.apply_level(staged, tokens, sensitivity_level)                 # 5b. the level's redaction rules
    extracted_fields = staged["extracted_fields"]
    redacted_text = staged["redacted_text"]

    # unknown type: nothing to check the detectors against, so no readable text leaves (fields are None anyway)
    if document_type == DocumentType.UNKNOWN:
        warnings.append("unknown document type: no full text or redacted file, only type, level and counts")
        redacted_text = None
    # a type that always carries a name or an ID but shows none: the detectors likely missed it, so nothing leaves
    if missing := sensitivity.missing_expected(tokens.found | set(redaction_counts), document_type):
        warnings.append(f"expected personal data not found ({', '.join(missing)}): "
                        "no LLM call, no redacted file or text")
        redacted_text = None
        trace.append({"stage": "llm", "outcome": "blocked_expected_pii_missing", "missing": missing, "llm_used": False})
        filled: set[str] = set()
    else:
        filled = llm_assist(spec, extracted_fields, redacted_text, text, sensitivity_level,
                            doc_id, gateway or LlmGateway(MockProvider()), trace)  # 6. LLM, by policy
        if trace[-1].get("outcome") == "document_too_long":
            warnings.append("the document is too long for the LLM: only the fields found by rules are filled")
        if filled:  # "billing_period: not found" covers billing_period_start and _end
            empty = tuple(name for name, value in extracted_fields.items() if value is None)
            warnings = [w for w in warnings if not w.endswith(": not found")
                        or any(name.startswith(w.removesuffix(": not found")) for name in empty)]
    if filled and spec is not None and spec.revalidate is not None and extracted_fields is not None:
        validation_errors = spec.revalidate(extracted_fields)

    conf = confidence(extracted_fields, method, validation_errors)
    for name in filled:
        conf[name] = FieldConfidence(confidence=LLM_CONFIDENCE, source="llm")

    result = ProcessingResult(
        document_type=document_type,
        sensitivity_level=sensitivity_level,
        extracted_fields=extracted_fields,
        field_confidence=conf,
        validation_errors=validation_errors,
        warnings=warnings,
        redaction_counts=dict(redaction_counts),
        redacted_text=redacted_text,
        processing_trace=trace,
    )
    return result.model_dump(mode="json"), tokens.originals
