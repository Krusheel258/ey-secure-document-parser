# Submission Summary

## Time Spent
Built over 13–14 December 2026 in thin end-to-end iterations; the commit history shows the order of the work
(skeleton → loops 1–4 → Postgres → hardening → realistic samples and docs). The full step-by-step story is in
[`docs/BUILD-LOG.md`](docs/BUILD-LOG.md).

## What Was Completed
- **Ingestion & Lifecycle API (`app/api/`, `app/services/`):** Async `POST /documents` (`PDF`, `PNG`/`JPG`, `DOCX`, `CSV`, `XLSX`, `JSON`) with SHA-256 idempotency, magic-byte verification, `Content-Length` + chunked stream bounds, `GET /documents` (paginated), `GET /documents/{id}[?rehydrate=true][&include=text]`, `POST /documents/{id}/retry`, `GET /documents/{id}/redacted`, `/health`, `/ready`, `/metrics`, `X-API-Key` auth, `X-Request-ID` correlation, and OWASP headers.
- **Classification (`app/processing/classification/`):** Local multi-signal rule pipeline (`KeywordSignal`, `HeadingSignal`, `LayoutSignal`) with ambiguity margins, startup-validated YAML profiles, `UNKNOWN` fail-closed fallback, and a local-only Phase 2 model seam (`15/15` on `eval/classifier_cases.json`).
- **Extraction (`app/processing/extraction/`):**
  - `CSV`/`XLSX`/`JSON`: deterministic parsing, data-first PII column detection, `BatchAnalyzerEngine` cell scanning, row truncation guard.
  - `EB_BILL`: value-first extraction with isolated Presidio engine, 5 boards (`BESCOM`, `TANGEDCO`, `MSEDCL`, `TSSPDCL`, `AEML`) as entries in one `electricity_bill/rules.yaml`, arithmetic & date checks.
  - `SALE_DEED`: multi-party extraction (sellers/buyers/witnesses, relationships, Indian numbering & words-vs-figures check).
  - `PUBLIC_NOTICE`: header-first title, authority, date, and reference extraction + LLM summary step.
- **Sensitive Data Protection (`app/processing/privacy/`):** Presidio + Verhoeff Aadhaar + PAN + IFSC + context rules + `en_core_web_trf` NER (selected via 4-model bake-off), per-entity/per-level YAML redaction policy (`token`, `mask`, `remove`, `keep`), AES-256-GCM envelope vault with HKDF subkeys, Aadhaar never vaulted and always masked, true PDF deletion + scan pixel flattening + embedded image blanking + re-OCR verification.
- **LLM Gateway (`app/processing/llm/`):** Single gateway module (AST-enforced), policy routing (`PUBLIC` raw / `INTERNAL` & `CONFIDENTIAL` redacted / `RESTRICTED` & `UNKNOWN` blocked), `<document>` spotlighting + tag defusal, pre-send and post-response PII scans, strict `extra="forbid"` Pydantic validation + retry, exponential backoff, OpenAI-compatible provider + offline `MockProvider`, versioned YAML prompts, and one persisted trace per call in `llm_calls` (timed steps, tokens, outcome and prompt SHA-256; never the text).
- **Persistence & Ops (`app/storage/`, `docker compose up`):** PostgreSQL 18 (`documents`, `vault_keys`, `vault_ciphertexts`, `jobs` with `FOR UPDATE SKIP LOCKED`, `llm_calls`, `audit_events`), configurable retention sweeper, standalone `python -m app.worker` scaling option.
- **UI & API docs:** one-page upload/review UI at `/` (same API, API key in the tab only) and Swagger at `/docs` with an Authorize button.
- **Bonus items done:** image-level redaction of scans with a before/after sample ([EVALUATION.md §4](EVALUATION.md#4-privacy--end-to-end-redaction-proofs)); the simple UI showing redacted vs rehydrated output.
- **Tests, Eval & Docs:** 144 passing unit/integration tests + 2 Postgres persistence tests (skipped unless `TEST_DATABASE_URL` is set), `eval/run_eval.py` & `eval/classifier_eval.py`, `README.md`, `DESIGN.md`, `EVALUATION.md`, `SUBMISSION.md`, and a [`docs/`](docs/README.md) section (architecture diagrams, decisions, assumptions, research, walkthrough answers, build log).

## What Was Not Completed (Intentional Scope / Future)
Bonus items not built: local LLM route for `RESTRICTED` documents, human-in-the-loop review queue, regional-language OCR, cross-document linking.

- **Regional Indian Language OCR packs** (Tamil, Kannada, Marathi, Hindi, Telugu — described in `DESIGN.md`; English Tesseract shipped).
- **Local LLM runtime in Compose** (e.g. Ollama container omitted so `docker compose up` remains fast and self-contained; `LLM_PROVIDER=ollama` / `LLM_BASE_URL` works out of the box when pointed at a local daemon).
- **HITL review queue / Cross-document linking / External KMS / Alembic migrations** (documented in `DESIGN.md` trade-offs & scaling path).

## Use of AI Coding Assistants
AI coding assistants (Claude Code and Gemini/Antigravity) were used for design research, code scaffolding, code review, production hardening, and generating synthetic test fixtures/documentation. All architectural choices, privacy boundaries, threat mitigations, and code paths were reviewed, tested against the suite and evaluation harness, and verified directly.
