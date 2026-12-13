from app.store.documents import Document


def run_pipeline(doc: Document) -> dict:
    """The worker's one hook: ingest → classify → extract → PII → (LLM gateway).
    Each iteration fills in one more stage; for now it only reports what it received."""
    return {"file_type": doc.file_type, "size_bytes": len(doc.content)}
