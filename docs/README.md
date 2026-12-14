# Documentation

| Document | What it answers |
|---|---|
| [`../README.md`](../README.md) | How to run it (`docker compose up --build`), configuration, API, example output |
| [`../DESIGN.md`](../DESIGN.md) | Architecture, PII data flow (trusted vs untrusted zone), threat model, trade-offs, scaling to ~1M docs/month |
| [`architecture.drawio`](architecture.drawio) | Diagrams (open in [diagrams.net](https://app.diagrams.net) or the VS Code Draw.io extension): page 1 system architecture, page 2 request flow |
| [`../EVALUATION.md`](../EVALUATION.md) | Measured accuracy: classification, exact field match (generator set + realistic samples), PII precision/recall, NER bake-off, latency |
| [`BUILD-LOG.md`](BUILD-LOG.md) | How it was built, step by step: every decision, user correction, mistake and fix, in order |
| [`../SUBMISSION.md`](../SUBMISSION.md) | What was built, time spent, what was skipped, use of AI assistants |
| [`../samples/README.md`](../samples/README.md) | The 12 realistic synthetic samples, which real layout each one copies |

## Try it

- **UI:** `http://localhost:8000/`: enter an API key from `API_KEYS`, drop a file, watch it process, rehydrate (rehydrator key
  only, audited), download the redacted PDF.
- **Swagger:** `http://localhost:8000/docs`: press **Authorize**, paste the `X-API-Key`, call any route.
- **Evaluate:** `uv run python -m eval.run_eval` (generator set) · `uv run python -m eval.local_real_eval samples` (realistic set).

## Architecture in one picture

```mermaid
flowchart LR
  C["UI / Swagger<br/>X-API-Key"] --> A["FastAPI<br/>auth · BodyLimit · magic bytes"]
  A --> S["DocumentService<br/>dedupe · encrypt · enqueue"]
  S --> P[("Postgres<br/>records · vault · queue · audit")]
  P --> W["Worker"]
  W --> R["read → classify → extract → detect PII<br/>→ tokens/vault → sensitivity → redact file"]
  R --> G["LLM Gateway<br/>policy → pre-send scan → call → validate → response scan"]
  G -. "tokens only (raw only if PUBLIC)" .-> L["External LLM<br/>(untrusted)"]
```
