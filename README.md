# EY Secure Document Parser

Upload a bill, a sale deed, a public notice or a spreadsheet. The service finds its type, extracts the fields, hides the
personal data and decides whether any text may go to an LLM. It reads PDF (digital or scanned), PNG, JPG, DOCX, CSV, XLSX and
JSON.

By default no real LLM is called: an offline mock answers. Any OpenAI-compatible provider can be switched on with the
[`LLM_*` settings](#environment-variables-envexample).

![Architecture](docs/diagrams/1-system-containers.svg)

### Documentation

This README covers setup, sample requests, performance and limitations. Everything else is in [`docs/`](docs):

| Read | For |
|---|---|
| [`DESIGN.md`](docs/DESIGN.md) | Architecture, where personal data goes, threats, trade-offs, [scaling](docs/DESIGN.md#6-scaling-to-1-million-documents-a-month) |
| [`EVALUATION.md`](docs/EVALUATION.md) | Accuracy, leak checks, speed, what still fails |
| [`SUBMISSION.md`](docs/SUBMISSION.md) | Hours, done and not done, AI use |
| [`ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Diagrams, and where to start reading the code |
| [`DECISIONS.md`](docs/DECISIONS.md) | What we chose and what we rejected |
| [`ASSUMPTIONS.md`](docs/ASSUMPTIONS.md) | How we read unclear parts of the brief; known limitations |
| [`WALKTHROUGH.md`](docs/WALKTHROUGH.md) | Answers to the brief's six discussion topics |
| [`RESEARCH.md`](docs/RESEARCH.md) | What we checked before choosing |

---

## 1. Quick Start

### Option A: Docker Compose (recommended)

You need Docker with at least 6 GB of memory. It starts PostgreSQL, the API and a worker.

**Step 1. Create your settings file**

```bash
cp .env.example .env
```

**Step 2. Create a master key**

This key encrypts the uploaded files and the original values. The command prints 44 random characters:

```bash
python3 -c "import os,base64; print(base64.b64encode(os.urandom(32)).decode())"
```

**Step 3. Put the key in `.env`**

Open `.env`, find `VAULT_MASTER_KEY=` and paste the whole output after the `=`, without quotes or spaces:

```
VAULT_MASTER_KEY=<paste the 44 characters here>
```

Nothing else has to change. The demo API keys are already in the file, and the LLM is an offline mock until you
[choose a real one](#use-a-real-llm-optional).

**Step 4. Start it**

```bash
docker compose up --build
```

The first build downloads the language models and can take 20 minutes. Later starts are much faster.

**Step 5. Check it and open it**

```bash
curl http://localhost:8000/ready
```

When it answers, open one of these:

| Address | What it is |
|---|---|
| `http://localhost:8000/` | The UI: see [Try it in the browser](#try-it-in-the-browser) |
| `http://localhost:8000/docs` | Swagger: press **Authorize** and enter `demo-viewer` |

Stop it with `Ctrl+C`, then `docker compose down`. Your documents are kept for the next start.

**More workers.** This runs the API without its own worker, plus two separate workers. Each process needs about 3 GB of memory
while starting and 1.5 GB after, so give Docker 10 GB or more:

```bash
RUN_WORKER=false docker compose --profile scaled up --build --scale worker=2
```

### Option B: without Docker

You need [uv](https://docs.astral.sh/uv/) and Tesseract (`brew install tesseract`, or `apt install tesseract-ocr`). Documents are kept
in memory and are gone when you stop the app, so no master key is needed.

```bash
uv sync
cp .env.example .env
uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

To keep documents in PostgreSQL instead, run `docker compose up -d db`, then set `VAULT_MASTER_KEY` (steps 2 and 3 above) and this
in `.env`:

```
DATABASE_URL=postgresql://parser:parser@localhost:5432/parser
```

### Use a real LLM (optional)

Set these in `.env` and restart. For Gemini:

```
LLM_PROVIDER=gemini
LLM_MODEL=gemini-3.8-flash
LLM_API_KEY=your-gemini-key
LLM_EXTRA_BODY={"reasoning_effort": "low"}
```

`.env.example` has the same block for OpenAI, Ollama and any other OpenAI-compatible server. Known providers need no address.

### Try it in the browser

Open `http://localhost:8000/`: a one-page UI over the same API (no extra backend).

| API key (from `.env.example`) | Role | Can do |
|---|---|---|
| `demo-viewer` | `viewer` | Upload, list, see redacted results, download the redacted PDF |
| `demo-rehydrator` | `rehydrator` | All of the above, plus **Rehydrate** (original values; every view is written to the audit log) |

Every `/documents` route needs a key; change these in `.env` (`API_KEYS`) before any real use.

1. Paste `demo-viewer` into **API key**; it shows "✓ key accepted".
2. Drop a file from [`samples/`](samples/) (23 files, 3–5 per type; see its README), e.g. `tn_sale_deed_realistic.pdf`, `bescom_print_style.pdf` or `kyc_customers.xlsx`.
3. The result fills in when processing ends: document type, sensitivity, personal data found, and an **Extracted fields** table where tokens (`<PERSON_1>`) and masks (`XXXX XXXX XXXX`) are highlighted, with per-field confidence and source.
4. **Download redacted file** gives the redacted PDF (text removed, scans flattened). Structured files (CSV/XLSX/JSON) have none.
5. Switch the key to `demo-rehydrator` and press **Rehydrate (originals)**: tokens become the original values; Aadhaar and PAN stay masked. With `demo-viewer` the same button returns 403.

Expandable panels show the redacted full text (`?include=text`), the processing steps, and the raw JSON.

### Run the tests and the evaluation

```bash
uv run pytest -q
uv run python -m eval.classifier_eval
uv run python -m eval.run_eval
```

Five tests need PostgreSQL and are skipped without it. To include them:

```bash
docker compose up -d db
TEST_DATABASE_URL=postgresql://parser:parser@localhost:5432/parser uv run pytest -q
```

### Environment Variables (`.env.example`)

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `""` | Postgres connection string (the server needs the [pgmq](https://github.com/pgmq/pgmq) extension, included in the compose image); empty uses in-memory stores (dev/tests) |
| `STORAGE_DIR` | `data/uploads` | Encrypted original & redacted PDF directory |
| `VAULT_MASTER_KEY` | `""` | Base64-encoded 32-byte key (mandatory when `DATABASE_URL` is set); split via HKDF for file store vs vault |
| `API_KEYS` | `{}` | JSON map of `key -> role` (`viewer`, `rehydrator`) |
| `MAX_UPLOAD_MB` | `20` | Upload byte limit enforced on `Content-Length` and chunked streams |
| `RETENTION_DAYS` | `30` | Automatic expiry & shredding window for originals, redacted PDFs, vault, and records |
| `RETENTION_SWEEP_MINUTES` | `60` | Background retention sweep interval |
| `RUN_WORKER` | `true` | Run background worker thread(s) in API process (`false` for API-only replicas) |
| `WORKER_CONCURRENCY` | `1` | Worker threads per process |
| `DISABLE_DOCS` | `false` | Set `true` in production to disable `/docs`, `/redoc`, and `/openapi.json` |
| `LLM_PROVIDER` | `""` | `""`/`mock`, `gemini`, `openai`, `groq`, `openrouter`, `mistral`, `ollama`, or custom with `LLM_BASE_URL` |
| `LLM_MODEL` | `""` | Vendor model identifier |
| `LLM_API_KEY` | `""` | Provider API key |
| `LLM_BASE_URL` | `""` | Optional endpoint override (e.g. local Ollama/vLLM) |
| `LLM_EXTRA_BODY` | `{}` | Optional vendor JSON parameters (e.g. `{"reasoning_effort": "low"}`) |

---

## 2. Sample API Requests & Responses

All `/documents*` and `/metrics` routes require `X-API-Key`; `/health` and `/ready` remain open for probes.

### Upload a Document
```bash
curl -s -X POST http://localhost:8000/documents \
  -H "X-API-Key: demo-viewer" \
  -F "file=@samples/bescom_print_style.pdf"
```
```json
{
  "document_id": "2c8d3f6a-1b42-4c8d-9b3e-52f8c7a90123",
  "status": "QUEUED"
}
```

### Get Redacted Result (Default — Safe for Downstream Consumers)
```bash
curl -s http://localhost:8000/documents/2c8d3f6a-1b42-4c8d-9b3e-52f8c7a90123 \
  -H "X-API-Key: demo-viewer"
```
```json
{
  "document_id": "2c8d3f6a-1b42-4c8d-9b3e-52f8c7a90123",
  "file_type": ".pdf",
  "size_bytes": 11341,
  "status": "DONE",
  "result": {
    "document_type": "EB_BILL",
    "sensitivity_level": "CONFIDENTIAL",
    "extracted_fields": {
      "board_name": "BESCOM",
      "state": "Karnataka",
      "consumer_number": "<ACCOUNT_NUMBER_1>",
      "consumer_name": "<PERSON_1>",
      "service_address": null,
      "billing_period_start": "2026-11-01",
      "billing_period_end": "2026-11-30",
      "bill_date": "2026-12-01",
      "due_date": "2026-12-15",
      "units_consumed": "164",
      "previous_reading": "15238",
      "current_reading": "15402",
      "tariff_category": "LT2a(i)",
      "fixed_charges": "290.00",
      "energy_charges": "1093.80",
      "taxes": "124.83",
      "total_amount": "1554.63",
      "other_charges": [{"label": "FAC", "amount": "46.00"}]
    },
    "field_confidence": {
      "consumer_name": {"confidence": 0.95, "source": "deterministic"},
      "total_amount": {"confidence": 0.95, "source": "deterministic"}
    },
    "validation_errors": [],
    "warnings": ["service_address: not found"],
    "redaction_counts": {"PERSON": 1, "ACCOUNT_NUMBER": 1, "ADDRESS": 1, "LOCATION": 1, "IN_VEHICLE_REGISTRATION": 1},
    "redacted_text": null,
    "processing_trace": [
      {"stage": "extract_text", "method": "pdf_text_layer", "pages": 1, "chars": 2346},
      {"stage": "classify", "document_type": "EB_BILL", "decision_source": "rules"},
      {"stage": "extract_fields", "method": "value first (Presidio recognizers) + label context", "llm_used": false, "found": 14, "of": 15},
      {"stage": "sensitivity", "level": "CONFIDENTIAL", "rule": "found: personal data: ['ACCOUNT_NUMBER', 'ADDRESS', 'IN_VEHICLE_REGISTRATION']"},
      {"stage": "redact_document", "produced": true, "verified": true, "methods": ["pdf_redaction"]}
    ]
  },
  "error": null,
  "created_at": "2026-12-14T09:30:00Z"
}
```
Trimmed for length: the real response lists two more zero charges, has a `field_confidence` entry for every field and a few more trace steps.

### Rehydrate Originals (Authorized Role Only, Audited)
```bash
curl -s "http://localhost:8000/documents/2c8d3f6a-1b42-4c8d-9b3e-52f8c7a90123?rehydrate=true" \
  -H "X-API-Key: demo-rehydrator"
```
Returns the exact `DocumentView` with `<PERSON_1>` and `<ACCOUNT_NUMBER_1>` restored from the encrypted vault, and records `("rehydrate", doc_id, "rehydrator:<key_id>")` in `audit_events`. Aadhaar numbers are **never** vaulted and always remain masked (`XXXX XXXX XXXX`).

### `include=text` and `rehydrate=true` are two different switches

`include=text` decides **how much** you get. `rehydrate=true` decides **whether the values are real**.

| Request | Fields | Full page text | Who |
|---|---|---|---|
| `/documents/{id}` | `<PERSON_1>` | Not included | Any key |
| `?include=text` | `<PERSON_1>` | With tokens | Any key |
| `?rehydrate=true` | `Ramesh Kumar` | Not included | `rehydrator` only, audited |
| `?rehydrate=true&include=text` | `Ramesh Kumar` | With real values | `rehydrator` only, audited |

Aadhaar stays masked in all four. If a document was withheld (for example type `UNKNOWN`), there is no text to return. With
`rehydrate=true` the text field is still called `redacted_text`, although it then holds real values.

### Additional Endpoints
- `GET /documents/{id}?include=text` — Also return `redacted_text` (full tokenized text, one entry per page). Left out by default because it can be far larger than the fields; combines with `?rehydrate=true`
- `GET /documents?limit=50&offset=0&status=DONE` — Paginated document listing
- `GET /documents/{id}/redacted` — Download redacted PDF (true object removal / flattened image + scrubbed metadata)
- `POST /documents/{id}/retry` — Re-queue a `FAILED` document (`202` or `409`); one conditional `UPDATE … WHERE status='FAILED'`, so concurrent retries queue it once
- `GET /metrics` — Operational counts (`documents_by_status`, `documents_by_type`, `documents_by_sensitivity`, `redaction_counts`, `llm_calls_by_outcome`, `jobs_waiting`, `jobs_dead`)
- `GET /health` & `GET /ready` — Liveness and readiness (`models`, `worker`, `database`)

---

## 3. DPDP Act, 2023

- **Purpose limitation:** filenames are dropped at upload. Real values are seen only through `?rehydrate=true`, by an allowed
  role, and each view is audited.
- **Data minimisation:** spreadsheets, deeds and complete bills never use an LLM. Other documents send tokens only, unless the
  document is public and has no personal data.
- **Storage limitation:** originals, redacted files, vault entries and results are deleted after `RETENTION_DAYS` (30 by default).
- **Aadhaar:** all 12 digits are masked, never stored in the vault, and stay masked on rehydrate.

---

## 4. Performance & Cost

Measured with `eval/run_eval.py` on one Apple Silicon laptop, CPU only. The bottleneck is OCR; details are in
[EVALUATION.md](docs/EVALUATION.md#6-speed).

| Document | Time |
|---|---|
| 1-page digital bill | 0.7–1.0 s |
| 3-page digital deed | 1.2 s |
| 5-page scan, 150 dpi, tilted | 6.5 s (1.3 s a page) |

| Document | LLM cost |
|---|---|
| Spreadsheets, deeds, unknown types, complete bills | $0: no LLM call |
| Public notices, bills with missing fields | about $0.0001–$0.0004 each (estimate at `gemini-2.5-flash` / `gpt-4o-mini` prices) |

---

## 5. Assumptions & Known Limitations

- Deeds are `RESTRICTED`, so they are read by local rules and never sent to an external LLM.
- Types outside the brief (rental deeds, tax receipts) become `UNKNOWN`: no text and no redacted file are released.
- OCR is English only and corrects tilt up to 3°. Blurry or sideways pages lose most fields.
- Two partial address leaks remain in 17 test scans and photos: [what still fails](docs/EVALUATION.md#5-what-still-fails).
- Confidence values are simple scores, not probabilities.
- Vault keys and encrypted values share one database; complete erasure from backups needs a separate key service.

The full list is in [ASSUMPTIONS.md](docs/ASSUMPTIONS.md).

---

## 6. Where each deliverable is

| Brief (§7, §9, §11) | Where |
|---|---|
| Setup, sample requests/responses, assumptions + limitations | This file: [§1](#1-quick-start), [§2](#2-sample-api-requests--responses), [§5](#5-assumptions--known-limitations) |
| DESIGN.md: architecture, PII data flow, threat model, trade-offs, scaling to ~1M docs/month | [DESIGN.md](docs/DESIGN.md) (more diagrams in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)) |
| Synthetic dataset: 3+ EB bills from 2+ states with 1+ scanned, 2 deeds, 1 structured file, 1 public document | [`samples/`](samples/), 23 files: 5 bills (Karnataka, Tamil Nadu, Telangana, Maharashtra), 5 deeds (one scanned, one DOCX), 5 notices, 4 structured files, 4 out-of-scope files. [`samples-scanned/`](samples-scanned/): 17 scans and photos of them |
| Unit tests for PII detectors, incl. Aadhaar checksum and false positives | [`tests/test_pii.py`](tests/test_pii.py) (e.g. `test_aadhaar_needs_the_checksum_or_its_label`, `test_words_dates_and_serial_numbers_are_not_pii`) |
| Integration test: no sensitive value reaches the LLM (spy provider) | [`tests/test_no_pii_reaches_the_llm.py`](tests/test_no_pii_reaches_the_llm.py) |
| Extraction tests on the dataset | [`tests/test_electricity_bill.py`](tests/test_electricity_bill.py), [`tests/test_sale_deed.py`](tests/test_sale_deed.py) |
| Evaluation: field accuracy, PII precision/recall | [EVALUATION.md](docs/EVALUATION.md) |
| Hours, done / not done, AI use | [SUBMISSION.md](docs/SUBMISSION.md) |
| Bonus: image redaction with before/after, simple UI | [EVALUATION.md §4](docs/EVALUATION.md#4-proof-that-personal-data-does-not-leak), [Try it in the browser](#try-it-in-the-browser) |
