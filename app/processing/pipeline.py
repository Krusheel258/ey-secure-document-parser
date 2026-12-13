from app.domain.document import Document
from app.processing.stages import eb_bill, pdf_text, structured


def run_pipeline(doc: Document, content: bytes) -> tuple[dict, dict[str, str]]:
    """The worker's one hook: ingest → classify → extract → PII → (LLM gateway).
    Returns (result shown to clients, token → original value for the vault).
    Each loop routes one more file type to its stage (in processing/stages/)."""
    if doc.file_type in structured.STRUCTURED_TYPES:
        return structured.process(doc.file_type, content)
    if doc.file_type == ".pdf" or doc.file_type in pdf_text.IMAGE_TYPES:
        return eb_bill.process(*pdf_text.extract(content, doc.file_type))  # loop 4: classifier here (deed, notice)
    return {"file_type": doc.file_type, "size_bytes": len(content)}, {}  # PDF/DOCX/images: next loops
