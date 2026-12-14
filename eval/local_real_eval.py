"""Run the pipeline against local web-fetched real samples in data/real-samples/ (git-ignored).
Exits 0 with a notice if data/real-samples/ is absent (e.g., on a clean submission clone).

    .venv/bin/python -m eval.local_real_eval
"""
import json
import time
from pathlib import Path

import pymupdf

from app.domain.document import Document
from app.processing import pipeline
from app.processing.privacy import pii

REAL_DIR = Path("data/real-samples")
OUT_FILE = Path("data/real-samples-report.json")
MAX_TEST_PAGES = 5


def _clip_pdf(raw: bytes) -> bytes:
    with pymupdf.open(stream=raw, filetype="pdf") as src:
        if src.page_count <= MAX_TEST_PAGES:
            return raw
        out = pymupdf.open()
        out.insert_pdf(src, from_page=0, to_page=MAX_TEST_PAGES - 1)
        return out.tobytes()


def main() -> None:
    if not REAL_DIR.exists():
        print(f"No {REAL_DIR} directory present; skipping local real-sample evaluation.")
        return
    pii.warmup()
    rows = []
    for path in sorted(REAL_DIR.iterdir()):
        if not path.is_file():
            continue
        raw = path.read_bytes()
        ext = path.suffix.lower()
        if ext == ".pdf":
            raw = _clip_pdf(raw)
        t0 = time.perf_counter()
        res, _orig, red = pipeline.run_pipeline(Document(path.name, ext, "", len(raw)), raw)
        dt = round(time.perf_counter() - t0, 2)
        red_step = next((s for s in res["processing_trace"] if s.get("stage") == "redact_document"), {})
        row = {
            "file": path.name,
            "document_type": res["document_type"],
            "sensitivity_level": res["sensitivity_level"],
            "redacted_pdf": red is not None,
            "redact_reason": red_step.get("reason", "ok"),
            "redaction_counts": res["redaction_counts"],
            "time_s": dt,
        }
        rows.append(row)
        print(
            f"{row['file']:22} type={row['document_type']:13} level={row['sensitivity_level']:12} "
            f"red_pdf={str(row['redacted_pdf']):5} reason={row['redact_reason']} time={dt}s"
        )
    OUT_FILE.write_text(json.dumps(rows, indent=2))
    print(f"\nSaved {len(rows)} results to {OUT_FILE} (git-ignored).")


if __name__ == "__main__":
    main()
