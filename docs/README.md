# Documentation

![Architecture](diagrams/1-system-containers.svg)

## The brief's deliverables (repository root)

| Document | What it answers |
|---|---|
| [`README.md`](../README.md) | Setup and run (`docker compose up --build`), sample requests and responses, DPDP alignment, performance and cost, assumptions and limitations |
| [`DESIGN.md`](../DESIGN.md) | Architecture, PII data flow (trusted vs untrusted zone), threat model, trade-offs, scaling to ~1M documents/month |
| [`EVALUATION.md`](../EVALUATION.md) | Measured field accuracy and PII precision/recall, the classifier, the name-model bake-off, latency |
| [`SUBMISSION.md`](../SUBMISSION.md) | What was built, what was not, use of AI assistants |

## Supporting documents (this folder)

| Document | What it answers |
|---|---|
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | HLD (system containers, trust boundary) and LLD (worker components, document sequence, class diagrams of the contracts and strategies, PII zones, job states, data model), code map |
| [`DECISIONS.md`](DECISIONS.md) | 34 design decisions: what we chose, why, what we rejected |
| [`ASSUMPTIONS.md`](ASSUMPTIONS.md) | How we read the ambiguous parts of the brief; known limitations, measured |
| [`RESEARCH.md`](RESEARCH.md) | Prior art and real-document study behind each choice (bill layouts, deeds, masking rules, OCR, gateway, NER bake-off) |
| [`WALKTHROUGH.md`](WALKTHROUGH.md) | Answers to the brief's six walkthrough topics, each pointing to the code |
| [`BUILD-LOG.md`](BUILD-LOG.md) | How it was built, step by step: decisions, corrections, mistakes and fixes, in order |
| [`diagrams/`](diagrams) | The SVG diagrams, their source-pinned JSON in `diagrams/src/`, and `architecture.drawio` (editable in diagrams.net) |
| [`../samples/README.md`](../samples/README.md) | The 23 realistic synthetic samples, which public layout each one copies, and how they are scored |

## Try it

- **UI:** `http://localhost:8000/`: enter an API key (`demo-viewer` or `demo-rehydrator` from `.env.example`), drop a file, watch it process, rehydrate (rehydrator
  key only, audited), download the redacted PDF.
- **Swagger:** `http://localhost:8000/docs`: press **Authorize**, paste the `X-API-Key`, call any route.
- **Evaluate:** `uv run python -m eval.run_eval` (generator set) · `uv run python -m eval.local_real_eval samples` (realistic set).
- **Test:** `uv run pytest -q`.
