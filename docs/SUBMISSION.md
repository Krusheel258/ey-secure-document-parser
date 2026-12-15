# Submission summary

## Time spent

Roughly 13–15 hours, spread over 13–15 December 2026. The commits on `main` show the steps in order.

## Done

- **Upload and results:** PDF, PNG, JPG, DOCX, CSV, XLSX and JSON. Background processing, retry, list, redacted download, health
  and metrics. API keys with two roles.
- **Document type and sensitivity:** local rules, and `UNKNOWN` when unclear.
- **Extraction:** bills from five electricity boards, sale deeds, public notices and structured files, with a confidence and
  source for each field.
- **Personal data:** detection, tokens or masks set by configuration, encrypted vault, Aadhaar never stored, and redaction of
  the file itself.
- **LLM gateway:** the only way to an LLM, with checks before and after each call. It runs on an offline mock by default.
- **Operations:** PostgreSQL, a job queue, retention, separate workers and `docker compose up`.
- **Bonus:** redacted scans with a [before and after sample](EVALUATION.md#4-proof-that-personal-data-does-not-leak), and a simple
  UI showing redacted and original values.
- **Tests:** 153 unit and integration tests, and 5 more that need Postgres. Evaluation scripts for accuracy, leaks and speed.

## Not done

- Bonus items: a local LLM route for `RESTRICTED` documents, a human review queue, regional-language OCR, and linking related
  documents.
- For production: a separate key service, company login and database migrations. See the [trade-offs](DESIGN.md#5-trade-offs).
- A full evaluation with a real LLM. We tried Gemini on 7 samples ([what we saw](EVALUATION.md#7-a-first-look-at-a-real-llm)); all scores
  use the offline mock.

## Where each deliverable is

| Brief (§7, §9, §11) | Where |
|---|---|
| Setup, sample requests/responses, assumptions + limitations | [README](../README.md) |
| DESIGN.md: architecture, PII data flow, threat model, trade-offs, scaling to ~1M docs/month | [DESIGN.md](DESIGN.md) (more diagrams in [ARCHITECTURE.md](ARCHITECTURE.md)) |
| Synthetic dataset: 3+ EB bills from 2+ states with 1+ scanned, 2 deeds, 1 structured file, 1 public document | [`samples/`](../samples/), 23 files: 5 bills (Karnataka, Tamil Nadu, Telangana, Maharashtra), 5 deeds (one scanned, one DOCX), 5 notices, 4 structured files, 4 out-of-scope files. [`samples-scanned/`](../samples-scanned/): 17 scans and photos of them |
| Unit tests for PII detectors, incl. Aadhaar checksum and false positives | [`tests/test_pii.py`](../tests/test_pii.py) (e.g. `test_aadhaar_needs_the_checksum_or_its_label`, `test_words_dates_and_serial_numbers_are_not_pii`) |
| Integration test: no sensitive value reaches the LLM (spy provider) | [`tests/test_no_pii_reaches_the_llm.py`](../tests/test_no_pii_reaches_the_llm.py) |
| Extraction tests on the dataset | [`tests/test_electricity_bill.py`](../tests/test_electricity_bill.py), [`tests/test_sale_deed.py`](../tests/test_sale_deed.py) |
| Evaluation: field accuracy, PII precision/recall | [EVALUATION.md](EVALUATION.md) |
| Hours, done / not done, AI use | This file |
| Bonus: image redaction with before/after, simple UI | [EVALUATION.md §4](EVALUATION.md#4-proof-that-personal-data-does-not-leak), the UI at `http://localhost:8000/` |

## Use of AI coding assistants

AI coding assistants (Claude Code and Gemini/Antigravity) were used for design research, code scaffolding, code review, production hardening, and generating synthetic test fixtures/documentation. All architectural choices, privacy boundaries, threat mitigations, and code paths were reviewed, tested against the suite and evaluation harness, and verified directly.
