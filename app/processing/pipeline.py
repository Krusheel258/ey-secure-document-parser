from app.domain.document import Document
from app.processing.stages import structured


def run_pipeline(doc: Document, content: bytes) -> dict:
    """The worker's one hook: ingest → classify → extract → PII → (LLM gateway).
    Each iteration routes one more file type to its stage (in processing/stages/)."""
    if doc.file_type in structured.STRUCTURED_TYPES:
        return structured.process(doc.file_type, content)
    return {"file_type": doc.file_type, "size_bytes": len(content)}  # PDF/DOCX/images: next iterations
