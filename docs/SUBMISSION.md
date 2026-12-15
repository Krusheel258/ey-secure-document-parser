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
- **Tests:** 151 unit and integration tests, and 5 more that need Postgres. Evaluation scripts for accuracy, leaks and speed.

## Not done

- Bonus items: a local LLM route for `RESTRICTED` documents, a human review queue, regional-language OCR, and linking related
  documents.
- For production: a separate key service, company login and database migrations. See the [trade-offs](DESIGN.md#5-trade-offs).
- Prompts were not evaluated against a real LLM; all scores use the offline mock.

## Use of AI coding assistants

AI coding assistants (Claude Code and Gemini/Antigravity) were used for design research, code scaffolding, code review, production hardening, and generating synthetic test fixtures/documentation. All architectural choices, privacy boundaries, threat mitigations, and code paths were reviewed, tested against the suite and evaluation harness, and verified directly.
