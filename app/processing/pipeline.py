from app.domain.document import Document
from app.processing.stages import eb_bill, pdf_text, pii, redact_document, structured


def run_pipeline(doc: Document, content: bytes) -> tuple[dict, dict[str, str], bytes | None]:
    """The worker's one hook: ingest → classify → extract → PII → redacted document → (LLM gateway).
    Returns (result shown to clients, token → original value for the vault, redacted file or None).
    Each loop routes one more file type to its stage (in processing/stages/)."""
    if doc.file_type in structured.STRUCTURED_TYPES:
        # shortcut: no redacted CSV/XLSX file; the masked tables in the result are the redacted copy
        return *structured.process(doc.file_type, content), None
    if doc.file_type == ".pdf" or doc.file_type in pdf_text.IMAGE_TYPES:
        pdf = pdf_text.to_pdf(content, doc.file_type)
        pages, method = pdf_text.read(pdf)
        tokens = pii.Tokens()
        # loop 4: classifier here (deed, notice)
        result, originals = eb_bill.process([pdf_text.text_of(p) for p in pages], method, tokens)
        redacted, step = redact_document.redact(pdf, pages, tokens.hidden)
        result["processing_trace"].append(step)
        return result, originals, redacted
    return {"file_type": doc.file_type, "size_bytes": len(content)}, {}, None  # DOCX: loop 4
