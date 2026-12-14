# Submission Summary

## Time Spent
- **Total effort:** ~13 hours across 2026-12-13 – 2026-12-14 (within the 10–14 hour guideline):
  - Architecture, API/service layering, structured slice, token vault & RBAC rehydration: ~3.5 h
  - Value-first EB bill extraction (YAML boards), Tesseract OCR + deskewing, and true PDF redaction + re-OCR verification: ~3.5 h
  - Local multi-signal classifier, sale deed & public notice extractors, DOCX parser, LLM gateway (policy, spotlighting, pre-send/response scans), and Postgres + Docker Compose: ~3.5 h
  - Production hardening (HKDF subkeys, magic-byte & chunked upload guards, isolated EB analyzer, batch table scanning, standalone worker, OCR backoff, AST boundary tests) + evaluation & docs: ~2.5 h

## What Was Completed
- **Ingestion & Lifecycle API (`app/api/`, `app/services/`):** Async `POST /documents` (`PDF`, `PNG`/`JPG`, `DOCX`, `CSV`, `XLSX`, `JSON`) with SHA-256 idempotency, magic-byte verification, `Content-Length` + chunked stream bounds, `GET /documents` (paginated), `GET /documents/{id}[?rehydrate=true]`, `POST /documents/{id}/retry`, `DELETE /documents/{id}`, `GET /documents/{id}/redacted`, `/health`, `/ready`, `/metrics`, `X-API-Key` auth, `X-Request-ID` correlation, and OWASP headers.
- **Classification (`app/processing/classification/`):** Local multi-signal rule pipeline (`KeywordSignal`, `HeadingSignal`, `LayoutSignal`) with ambiguity margins, startup-validated YAML profiles, `UNKNOWN` fail-closed fallback, and a local-only Phase 2 model seam (`15/15` on `eval/classifier_cases.json`).
- **Extraction (`app/processing/extraction/`):**
  - `CSV`/`XLSX`/`JSON`: deterministic parsing, data-first PII column detection, `BatchAnalyzerEngine` cell scanning, row truncation guard.
  - `EB_BILL`: value-first extraction with isolated Presidio engine, 5 boards (`BESCOM`, `TANGEDCO`, `MSEDCL`, `TSSPDCL`, `AEML`) as entries in one `electricity_bill/rules.yaml`, arithmetic & date checks.
  - `SALE_DEED`: multi-party extraction (sellers/buyers/witnesses, relationships, Indian numbering & words-vs-figures check).
  - `PUBLIC_NOTICE`: header-first title, authority, date, and reference extraction + LLM summary step.
- **Sensitive Data Protection (`app/processing/privacy/`):** Presidio + Verhoeff Aadhaar + PAN + IFSC + context rules + `en_core_web_trf` NER (selected via 4-model bake-off), per-entity/per-level YAML redaction policy (`token`, `mask`, `remove`, `keep`), AES-256-GCM envelope vault with HKDF subkeys, Aadhaar never vaulted and always masked, true PDF deletion + scan pixel flattening + embedded image blanking + re-OCR verification.
- **LLM Gateway (`app/processing/llm/`):** Single gateway module (AST-enforced), policy routing (`PUBLIC` raw / `INTERNAL` & `CONFIDENTIAL` redacted / `RESTRICTED` & `UNKNOWN` blocked), `<document>` spotlighting + tag defusal, pre-send and post-response PII scans, strict `extra="forbid"` Pydantic validation + retry, exponential backoff, OpenAI-compatible provider + offline `MockProvider`, persisted `llm_calls` audit log (prompt SHA-256 only).
- **Persistence & Ops (`app/storage/`, `docker compose up`):** PostgreSQL 18 (`documents`, `vault_keys`, `vault_ciphertexts`, `jobs` with `FOR UPDATE SKIP LOCKED`, `llm_calls`, `audit_events`), configurable retention sweeper, standalone `python -m app.worker` scaling option.
- **UI & API docs:** one-page upload/review UI at `/` (same API, API key in the tab only) and Swagger at `/docs` with an Authorize button.
- **Tests, Eval & Docs:** 133 passing unit/integration tests + 2 Postgres persistence tests (skipped unless `TEST_DATABASE_URL` is set), `eval/run_eval.py` & `eval/classifier_eval.py`, `README.md`, `DESIGN.md`, `EVALUATION.md`, and `SUBMISSION.md`.

## What Was Not Completed (Intentional Scope / Future)
- **Regional Indian Language OCR packs** (Tamil, Kannada, Marathi, Hindi, Telugu — described in `DESIGN.md`; English Tesseract shipped).
- **Local LLM runtime in Compose** (e.g. Ollama container omitted so `docker compose up` remains fast and self-contained; `LLM_PROVIDER=ollama` / `LLM_BASE_URL` works out of the box when pointed at a local daemon).
- **HITL review queue / Cross-document linking / External KMS / Alembic migrations** (documented in `DESIGN.md` trade-offs & scaling path).

## Use of AI Coding Assistants
AI coding assistants (Claude Code and Gemini/Antigravity) were used for design research, code scaffolding, code review, production hardening, and generating synthetic test fixtures/documentation. All architectural choices, privacy boundaries, threat mitigations, and code paths were reviewed, tested against the suite and evaluation harness, and verified directly.
