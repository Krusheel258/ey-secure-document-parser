from app.domain.document import Document


def run_pipeline(doc: Document, content: bytes) -> dict:
    """The worker's one hook: ingest → classify → extract → PII → (LLM gateway).
    Each iteration adds one more stage (in processing/stages/); for now it only reports what it received."""
    return {"file_type": doc.file_type, "size_bytes": len(content)}
