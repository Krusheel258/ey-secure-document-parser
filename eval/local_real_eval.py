"""Run the pipeline against local web-fetched real samples in data/real-samples/ (git-ignored).
Exits 0 with a notice if data/real-samples/ is absent (e.g., on a clean submission clone).
If data/real-samples/expected.json exists ({file: {"document_type", "sensitivity_level", "fields": {...}}}, labelled by
hand from each page), every labelled value is scored exactly, as in eval/run_eval.py.

    .venv/bin/python -m eval.local_real_eval
"""
import json
import re
import sys
import time
from pathlib import Path

import pymupdf

from app.domain.document import Document
from app.processing import pipeline
from app.processing.privacy import pii
from app.processing.reading import reader
from eval.run_eval import _flat, same

REAL_DIR = Path(sys.argv[1] if len(sys.argv) > 1 else "data/real-samples")  # e.g. `samples` (committed synthetic set)
OUT_FILE = Path("data") / f"{REAL_DIR.name}-report.json"
EXPECTED = REAL_DIR / "expected.json"
MAX_TEST_PAGES = 5


def _clip_pdf(raw: bytes) -> bytes:
    with pymupdf.open(stream=raw, filetype="pdf") as src:
        if src.page_count <= MAX_TEST_PAGES:
            return raw
        out = pymupdf.open()
        out.insert_pdf(src, from_page=0, to_page=MAX_TEST_PAGES - 1)
        return out.tobytes()


GENERIC = {"flat", "house", "plot", "road", "cross", "street", "society", "gardens", "enclave", "gali"}  # not personal alone


def leaks(values: list[str], text: str) -> list[str]:
    """Return every personal value of which any identifying part survives in ``text``.

    Name: any word of 4+ letters. ID or phone: its characters, however they are spaced. Address (has digits and
    words): any part before the city, so "Flat No. 104, Laxmi Enclave" leaks if either half is readable.
    """
    text = " ".join(text.casefold().split())
    words, packed = set(re.findall(r"[^\W\d_]+", text)), re.sub(r"[\W_]", "", text)
    out = []
    for value in values:
        v = " ".join(value.casefold().split())
        if not re.search(r"\d", v):
            found = any(w in words for w in re.findall(r"[^\W\d_]{4,}", v) if w not in GENERIC)
        elif re.search(r"\d.*[a-z]{4}|[a-z]{4}.*\d", v) and " " in v:
            parts = [x.strip() for x in v.split(",")]
            found = any(len(x) >= 8 and x in text for x in (parts[:-1] or parts))
        else:
            found = re.sub(r"[\W_]", "", v) in packed
        if found or v in text:
            out.append(value)
    return out


def main() -> None:
    if not REAL_DIR.exists():
        print(f"No {REAL_DIR} directory present; skipping local real-sample evaluation.")
        return
    pii.warmup()
    expected = json.loads(EXPECTED.read_text()) if EXPECTED.exists() else {}
    rows = []
    for path in sorted(REAL_DIR.iterdir()):
        if not path.is_file() or path.name == EXPECTED.name or path.suffix.lower() == ".md":
            continue
        raw = path.read_bytes()
        ext = path.suffix.lower()
        if ext == ".pdf":
            raw = _clip_pdf(raw)
        t0 = time.perf_counter()
        res, originals, red = pipeline.run_pipeline(Document(path.name, ext, "", len(raw)), raw)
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
        if want := expected.get(path.name):
            got = _flat(pii.restore_tokens(res, originals)["extracted_fields"] or {}) | {
                "document_type": res["document_type"], "sensitivity_level": res["sensitivity_level"]}
            labels = {"document_type": want["document_type"], "sensitivity_level": want["sensitivity_level"],
                      **_flat(want.get("fields", {}))}
            row["misses"] = {k: [got.get(k), v] for k, v in labels.items() if not same(got.get(k), v)}
            row["score"] = f"{len(labels) - len(row['misses'])}/{len(labels)}"
            # what a viewer can get: the whole result (fields, full text, trace) and the redacted file, read back
            shown = json.dumps(res, ensure_ascii=False).replace("\\n", " ")
            if red is not None:
                shown += " " + " ".join(reader.text_of(p) for p in reader.read(red)[0])
            row["pii_leaked"] = leaks(want.get("pii", []), shown)
            row["pii_hidden"] = f"{len(want.get('pii', [])) - len(row['pii_leaked'])}/{len(want.get('pii', []))}"
        rows.append(row)
        print(
            f"{row['file']:22} type={row['document_type']:13} level={row['sensitivity_level']:12} "
            f"red_pdf={row['redacted_pdf']!s:5} reason={row['redact_reason']} time={dt}s score={row.get('score', '-')} "
            f"pii_hidden={row.get('pii_hidden', '-')}"
        )
    scored = [r for r in rows if "score" in r]
    fields = [sum(int(r["score"].split("/")[i]) for r in scored) for i in (0, 1)]
    hidden = [sum(int(r["pii_hidden"].split("/")[i]) for r in scored) for i in (0, 1)]
    print(f"\nTotal: fields {fields[0]}/{fields[1]} · PII values hidden {hidden[0]}/{hidden[1]} · files {len(rows)}")
    for r in scored:
        if r["misses"] or r["pii_leaked"]:
            print(f"  {r['file']}: misses={list(r['misses'])} leaked={r['pii_leaked']}")
    OUT_FILE.write_text(json.dumps(rows, indent=2))
    print(f"\nSaved {len(rows)} results to {OUT_FILE} (git-ignored).")


if __name__ == "__main__":
    main()
