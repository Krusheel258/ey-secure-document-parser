"""PERSON detection: which MODEL finds Indian names best without flagging legal words? Model vs model, same test.

    uv run --group eval python -m eval.ner_bakeoff [real.pdf ...]

Test set: eval/ner_cases.json (48 names to find, 19 trap texts with none). Each model alone, then with our
honorific rules (privacy/rules.yaml `labelled`: Thiru/Sri/S/o …) added, which is what the product runs. Optional real PDFs (local
only): PERSON hits on their first pages = false alarms on public text (officer names aside). Results: eval/results/."""
import json
import re
import sys
import time
from pathlib import Path

CASES = json.loads(Path("eval/ner_cases.json").read_text())["cases"]
GLINER_LABELS = ["person", "name"]  # both map to PERSON; checkpoints differ in which wording they were trained on
THRESHOLDS = (0.3, 0.5, 0.7)        # GLiNER: one run at the lowest, the others filtered by score
CHUNK_CHARS = 1000                  # GLiNER v1 checkpoints read at most 384 tokens: split long pages by lines


def spacy_model(name):
    import spacy
    nlp = spacy.load(name, disable=["parser", "lemmatizer", "tagger", "attribute_ruler"])
    return lambda text: [(e.start_char, e.end_char, 1.0) for e in nlp(text).ents if e.label_ == "PERSON"]


def gliner_model(name):
    from gliner import GLiNER
    model = GLiNER.from_pretrained(name)

    def find(text):
        out = []
        for offset, chunk in _chunks(text):
            for e in model.predict_entities(chunk, GLINER_LABELS, threshold=min(THRESHOLDS)):
                out.append((offset + e["start"], offset + e["end"], e["score"]))
        return out
    return find


def _chunks(text):
    start = 0
    while start < len(text):
        end = len(text) if len(text) - start <= CHUNK_CHARS else (text.rfind("\n", start, start + CHUNK_CHARS) + 1 or start + CHUNK_CHARS)
        if end <= start:
            end = start + CHUNK_CHARS
        yield start, text[start:end]
        start = end


MODELS = {
    "spaCy en_core_web_lg (today)": lambda: spacy_model("en_core_web_lg"),
    "spaCy en_core_web_trf": lambda: spacy_model("en_core_web_trf"),
    "GLiNER urchade/gliner_multi_pii-v1": lambda: gliner_model("urchade/gliner_multi_pii-v1"),
    "GLiNER knowledgator/gliner-pii-base-v1.0": lambda: gliner_model("knowledgator/gliner-pii-base-v1.0"),
    "GLiNER nvidia/gliner-pii": lambda: gliner_model("nvidia/gliner-pii"),
}


def rules(text):
    from app.processing.privacy import pii
    return [(h.start, h.end, 1.0) for r in pii.analyzer().registry.recognizers
            if r.name == "labelled_person" for h in r.analyze(text, ["PERSON"])]


def gold_spans(case):
    return [[(m.start(), m.end()) for m in re.finditer(re.escape(p), case["text"])] for p in case["persons"]]


def overlaps(a, b): return a[0] < b[1] and b[0] < a[1]


def score(predictions):
    """predictions: one list of (start, end) per case → recall, false alarms (spans touching no gold name)."""
    found = false = 0
    by_group = {}
    for case, spans in zip(CASES, predictions):
        gold = gold_spans(case)
        hit = sum(any(overlaps(s, g) for s in spans for g in occ) for occ in gold)
        fp = sum(not any(overlaps(s, g) for occ in gold for g in occ) for s in spans)
        found, false = found + hit, false + fp
        g = by_group.setdefault(case["group"], [0, 0, 0])
        g[0], g[1], g[2] = g[0] + hit, g[1] + len(gold), g[2] + fp
    names = sum(len(c["persons"]) for c in CASES)
    return {"recall": round(found / names, 3), "found": found, "names": names, "false_alarms": false,
            "by_group": {k: f"{v[0]}/{v[1]} found, {v[2]} false" for k, v in by_group.items()}}


def real_pages(paths, pages=5):
    import pymupdf
    texts = []
    for p in paths:
        with pymupdf.open(p) as doc:
            texts += [doc[i].get_text() for i in range(min(pages, len(doc))) if doc[i].get_text().strip()]
    return texts


def main():
    real = real_pages(sys.argv[1:])
    rows = []
    for label, load in MODELS.items():
        try:
            t = time.perf_counter()
            find = load()
            load_s = time.perf_counter() - t
        except Exception as e:  # noqa: BLE001 an optional model may be missing: report it, bake off the rest
            print(f"{label}: could not load ({type(e).__name__}: {str(e)[:120]})", flush=True)
            continue
        t = time.perf_counter()
        raw = [find(c["text"]) for c in CASES]
        per_case_ms = (time.perf_counter() - t) / len(CASES) * 1000
        t = time.perf_counter()
        real_hits = [find(text) for text in real]
        per_page_ms = (time.perf_counter() - t) / max(len(real), 1) * 1000
        for th in (THRESHOLDS if label.startswith("GLiNER") else (None,)):
            keep = lambda spans, th=th: [(s, e) for s, e, sc in spans if th is None or sc >= th]
            alone = score([keep(s) for s in raw])
            with_rules = score([keep(s) + [(a, b) for a, b, _ in rules(c["text"])] for s, c in zip(raw, CASES)])
            row = {"model": label + (f" @ {th}" if th else ""), "alone": alone, "with_rules": with_rules,
                   "real_page_false_names": round(sum(len(keep(h)) for h in real_hits) / max(len(real), 1), 1),
                   "ms_per_case": round(per_case_ms), "ms_per_real_page": round(per_page_ms), "load_s": round(load_s, 1)}
            rows.append(row)
            print(json.dumps(row), flush=True)
    Path("eval/results").mkdir(exist_ok=True)
    Path("eval/results/ner_bakeoff.json").write_text(json.dumps(rows, indent=1))
    print(f"\nreal pages: {len(real)}\n| Model | Recall alone | False alarms alone | Recall + our rules | False + rules |"
          " False names per real page | ms per case | ms per real page |\n|---|---|---|---|---|---|---|---|")
    for r in rows:
        a, w = r["alone"], r["with_rules"]
        print(f"| {r['model']} | {a['recall']:.0%} ({a['found']}/{a['names']}) | {a['false_alarms']} | "
              f"{w['recall']:.0%} | {w['false_alarms']} | {r['real_page_false_names']} | {r['ms_per_case']} | {r['ms_per_real_page']} |")


if __name__ == "__main__":
    main()
