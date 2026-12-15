# Design decisions

These are the choices that shape the system. For each one: what we chose, why, and what we turned down. The full
step-by-step story, including mistakes and the reversals they caused, is in [`BUILD-LOG.md`](BUILD-LOG.md).

## Platform

| # | Decision | Why | Rejected |
|---|---|---|---|
| 1 | **Python 3.14 + FastAPI + Pydantic, managed with uv** | Presidio, spaCy, PyMuPDF and Tesseract all run in-process; Pydantic gives strict schemas at the API and LLM boundaries | Java/Spring with Presidio as a sidecar: one extra network hop for every PII check |
| 2 | **Modular monolith: one image, two processes (API, worker)** | A team this size gains nothing from more services; module boundaries are enforced by tests instead | Microservice per stage: raw text would have to cross process and network boundaries |
| 3 | **PostgreSQL for everything, including the job queue (the pgmq extension)** | One dependency for `docker compose up`. pgmq works like SQS: visibility timeout, delayed retries, at-least-once delivery. Limit: RDS, Cloud SQL and Azure do not list the extension, so there we would install its SQL or put SQS behind `JobQueue` | Redis/Celery or Kafka: more moving parts, at about 0.4 documents/s average load. Our own jobs table with `SKIP LOCKED` (the first version): the same behaviour with twice the code |
| 4 | **Every store sits behind a small `Protocol`, with in-memory and Postgres adapters** | Tests and local runs need no database; production swaps adapters by config | An ORM: hand-written SQL in `schema.sql` keeps the queries visible |
| 5 | **One worker processes a whole document; scale by adding processes** | Raw text never has to be stored between stages. The shared NLP engine gave identical results under 4 threads, so the default is one thread per process | A separate queue per stage, which would persist unredacted intermediate text |

## Privacy

| # | Decision | Why | Rejected |
|---|---|---|---|
| 6 | **Redact at the exit as well as the entry**: a final pass re-redacts every extracted field and table header before anything is stored or sent | An extractor that forgets a field must not leak it | Trusting each extractor to mask its own fields |
| 7 | **Value first, label second**: find a value by its own shape (checksum, regex, NER), and use labels only to name it or raise confidence | Labels vary by board and state; values do not | Label-driven extraction per board |
| 8 | **Detection = Presidio + Verhoeff Aadhaar + PAN/IFSC shape checks + context rules + spaCy `en_core_web_trf`** | trf won a 4-model bake-off on Indian names (96% found, 2 false alarms, 0 false names on real government pages) | `en_core_web_lg` (more false alarms); GLiNER (slower; kept as the upgrade path) |
| 9 | **Tokens, not masks, for reversible fields**: `<PERSON_1>`, consistent within one document, originals kept in an encrypted vault | The LLM can still reason about "who sold to whom"; authorised users can get the original back | Irreversible masks everywhere: they lose the data |
| 10 | **Aadhaar: all 12 digits masked, never stored in the vault, masked even on rehydrate** | Aadhaar Act / UIDAI storage rules; no rule requires showing the last 4 digits | A last-4 display (a one-function change if EY wants it) |
| 11 | **PIN code and IFSC stay visible** | On its own, neither identifies a person; the name next to them is already tokenized | Masking them: it costs readability and protects little |
| 12 | **Redaction policy is configured per entity and per level** (`token`, `mask`, `remove`, `keep` in `redaction.yaml`) | Policy changes become a config change with no code edit | Hard-coded masking |
| 13 | **Redact the document itself, not just the JSON**: true PDF text removal, scans flattened to pixels, metadata scrubbed, then the output is re-read and discarded if any PII survives | A black box drawn over selectable text is not redaction | Overlay boxes |
| 14 | **Files at rest use AES-256-GCM with HKDF subkeys; the document id is bound as AAD** | A stolen ciphertext cannot be swapped onto another document | One raw master key for everything |
| 15 | **Original filenames are never stored** | Filenames like `Ramesh_Aadhaar.pdf` are PII | Keeping them for the UI |

## Sensitivity and the LLM

| # | Decision | Why | Rejected |
|---|---|---|---|
| 16 | **Classify locally, with rules; UNKNOWN fails closed to RESTRICTED** | The level must be known before any external call, so an LLM classifier would be circular | An LLM or embeddings classifier (embeddings alone: 10/15; they cannot say "none of these") |
| 17 | **Classification is a staged pipeline of scored signals (keywords, heading, layout) with an ambiguity margin** | Adding a type means adding one YAML file; ties stay UNKNOWN | First-match keyword rules: an early version misread rental agreements |
| 18 | **Sensitivity = the stricter of the PII found and the PII expected for the type** | A deed where we find no PAN most likely means a detector missed it, so we fail closed | Level from the type alone, or from the found PII alone |
| 19 | **LLM policy follows the brief's table: PUBLIC → raw, INTERNAL/CONFIDENTIAL → tokens only, RESTRICTED/UNKNOWN → no call** | This is the brief's requirement; deeds are RESTRICTED, so they are extracted by local rules | Sending redacted deed text out |
| 20 | **One gateway module is the only path to any LLM** (enforced by an AST test): policy → spotlighting → pre-send PII scan → call with backoff → strict schema → response PII scan → one trace per call (timed steps, tokens, prompt hash; never the text) | The boundary is what gets graded, so it must be explainable code we own | LiteLLM / instructor, which hide the boundary; LLM Guard is archived |
| 21 | **Vendor-neutral: one OpenAI-compatible adapter, with the provider set by `LLM_*` config** | Gemini, OpenAI, Ollama and vLLM all speak this API; switching vendors is config only | One adapter per vendor SDK |
| 22 | **The LLM is used only where rules cannot do the job**: the public-notice summary and bill fields the rules missed | Cost is about $0 for most documents; results are deterministic and testable | LLM-first extraction |
| 23 | **Prompts are versioned files plus Pydantic reply schemas with `extra="forbid"`**; the version is logged on every call | Three steps do not need a prompt CMS; strict schemas stop the model adding fields | Free-text replies |

## Extraction

| # | Decision | Why | Rejected |
|---|---|---|---|
| 24 | **Each electricity board is one YAML entry of label variants**; no board-named Python | Adding a board is a config change (MSEDCL, TSSPDCL and AEML were added this way) | One extractor class per board |
| 25 | **Layout-aware labels**: a label counts if it is on the same line as the value, or above it and overlapping its columns | Real bills use a grid with labels above values | Line-by-line regex |
| 26 | **Totals are checked with arithmetic, including other charge lines; deed amounts are checked figures against words** (our own lakh/crore parser) | Validation catches OCR slips and extraction errors | Trusting the first number found |
| 27 | **OCR only for pages with no usable text layer**; deskew by projection profile (±3°); scale every page to A4 width | Digital pages are exact and fast; OCR is the bottleneck | OCR on every page |
| 28 | **Confidence and source per field** (`deterministic`, `ocr_rule`, `llm`), documented as a heuristic, not a calibrated probability | This is the brief's output contract, stated honestly | A single score per document |

## API and operations

| # | Decision | Why | Rejected |
|---|---|---|---|
| 29 | **Same bytes → same document id** (SHA-256) | Uploads are idempotent; re-uploading a FAILED document re-queues it | Deduplicating by filename |
| 30 | **Retry is a conditional `UPDATE … WHERE status='FAILED'`** | Two retries racing cannot queue the same document twice, across any number of processes | An in-process lock (one process only) |
| 31 | **Upload cap in pure ASGI middleware** that counts bytes as they arrive (both `Content-Length` and chunked uploads) | It rejects oversized bodies before FastAPI parses the form | Checking inside the route, which is too late |
| 32 | **API keys mapped to roles (`reader`, `rehydrator`); every rehydrate writes an audit event** | It proves the access model with two roles | OIDC (named as the production path) |
| 33 | **No delete endpoint; deletion happens through the retention sweep (`RETENTION_DAYS`)** | The brief asks for retention-based deletion, not a delete API | An ad-hoc delete route |
| 34 | **Rules and vocabulary live in each slice's YAML, loaded by one validated loader that fails at startup** | A typo in config stops the deploy, not a document | Settings scattered through the code |
