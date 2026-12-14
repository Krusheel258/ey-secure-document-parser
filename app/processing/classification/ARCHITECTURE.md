# Document classification

Decides **which kind of document** this is (so the right field extractor runs). It never decides how sensitive
the document is: that comes from the personal data found in it (`privacy/sensitivity.py`).

Classification runs **before** we know the sensitivity, so every stage runs locally. No text leaves the machine
here, and the pipeline refuses any stage with `runs_locally = False`.

## Flow

```
reader (PyMuPDF text layer / Tesseract OCR)
   │  page texts + Layout (orientation, words per page)
   ▼
DocumentContext ──► ClassificationPipeline ──► ClassificationResult
                      │ stage 1: RuleClassifier (Phase 1, today)
                      │ stage 2: local model     (Phase 2, only if evaluation asks for it)
                      ▼
          first stage with needs_fallback = False wins;
          none → UNKNOWN (→ RESTRICTED → never sent to an LLM)
```

| File | Role |
|---|---|
| `model.py` | The contract: `DocumentContext` in, `ClassificationResult` out, the `Classifier` protocol every stage implements |
| `classifier.py` | `ClassificationPipeline` (runs stages in order, logs metrics), `default_pipeline()`, `classify_text()` |
| `rule_classifier.py` | Phase 1 stage: scores every type from its profile, applies threshold and ambiguity margin |
| `signals.py` | Scoring strategies: `KeywordSignal`, `HeadingSignal`, `LayoutSignal` |
| `profiles.py` | Pydantic models for the rule files, validated at startup |
| `types/<type>.yaml` | One profile per document type: words, weights, thresholds, layout priors |
| `rules.yaml` | Settings shared by every type (`ambiguity_margin`) |

## Phase 1: how rules score a document

For each type, its signals are added up:

| Signal | Points |
|---|---|
| `strong_anchors` | `weight` × each *different* title-like phrase found anywhere (board names count for bills) |
| `supporting_terms` | `weight` × each *different* term of the type's vocabulary |
| `negative_terms` | negative `weight` × each term that says "not this type" (a gift deed is not a sale deed) |
| heading | `bonus` × (1 − line / 5) when an anchor sits on a short title line in the first 5 lines |
| layout | penalties when the page shape is wrong for the type (weak priors: 0 for text-only input) |

The decision works like this:
1. A type is **eligible** when it reaches its own `min_score` **and** `min_evidence` (the number of distinct
   anchor and supporting terms). A title alone never makes a type.
2. If no type is eligible, the result is unclassified.
3. If the top two eligible types score closer than `ambiguity_margin`, the result is also unclassified. We never
   guess between two types.
4. Otherwise the top type wins.

When a result is unclassified, it carries `needs_fallback = True`.

Matching is exact and whole-word, with case ignored ("lien" never matches inside "client").

**Adding a type:** add `types/<type>.yaml` and the `DocumentType` value, plus its extractor in
`processing/pipeline.py`. Then add labelled cases to `eval/classifier_cases.json` and run the eval.

**Tuning:** run `uv run python -m eval.classifier_eval`. It prints each case's top scores, the accuracy and the
share left unclassified, and exits 1 on any wrong label (it also runs inside the test suite). The weights are
set by hand from the sample documents, not learned. Change a weight only alongside an eval case that shows why.

## Metrics

Each document logs one structured line (`app.processing.classification.classifier`): the label,
`decision_source`, `needs_fallback`, the read method, the page count, the latency, and each type's total and
evidence count. It never logs document text. The processing trace of every result carries the same summary.
The rate of `needs_fallback` in production is the number that decides whether Phase 2 is worth building.

## Phase 2: a local model behind the fallback (not built)

When to build it: only when the logged `needs_fallback` rate, or wrong labels found in review, show documents
the rules can't separate (new layouts, OCR noise that breaks the anchors).

How it plugs in. No change to the rules or the callers is needed:
1. Write a class with `name`, `runs_locally = True` and `classify(ctx) -> ClassificationResult` with
   `decision_source = DecisionSource.LOCAL_MODEL`. It loads its model file once, from local disk.
2. Candidates, smallest first:
   - TF-IDF on character n-grams + logistic regression (scikit-learn). Robust to OCR typos, trains in seconds
     on CPU, a few MB on disk.
   - SetFit (a small sentence-transformer, few-shot): needs only about 8–16 labelled examples per type.
3. Train it offline on the documents the rules left unclassified, after a person has labelled them. The training
   data contains PII, so it stays on the same machine and goes through the same retention rules.
4. Have it return `needs_fallback = True` below its own confidence floor, so an unsure model still ends in
   UNKNOWN (fail closed).
5. Add it as the second stage in `default_pipeline()`, behind a config flag. Adopt it only if
   `eval.classifier_eval` (with the new cases added) improves without a single new wrong label.
