# EY Secure Document Parser

Upload a bill, a sale deed, a public notice or a spreadsheet. The service finds its type, extracts the fields, hides the
personal data and decides whether any text may go to an LLM. It reads PDF (digital or scanned), PNG, JPG, DOCX, CSV, XLSX and
JSON.

By default no real LLM is called: an offline mock stands in, so public notices get no summary. Any OpenAI-compatible provider
can be switched on with the [`LLM_*` settings](#other-options).

![Architecture](docs/diagrams/1-system-containers.svg)

### Documentation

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

## Quick start

You need Docker with at least 6 GB of memory.

**1. Create the settings file**

```bash
cp .env.example .env
```

**2. Create a master key.** It encrypts the files and the original values.

```bash
python3 -c "import os,base64; print(base64.b64encode(os.urandom(32)).decode())"
```

**3. Paste the output into `.env`**, with no quotes or spaces:

```
VAULT_MASTER_KEY=<paste here>
```

**4. Start**

```bash
docker compose up --build
```

The first build downloads the language models and takes about 5 to 10 minutes.

**5. Open** `http://localhost:8000/` and drop in a file from [`samples/`](samples/). The key `demo-viewer` is already filled in.
Swagger is at `http://localhost:8000/docs`: press **Authorize** and enter a key first.

### What is running

| Container | Job | Port |
|---|---|---|
| `app` | The API, the UI and one worker, in one process | 8000 |
| `db` | PostgreSQL, with the job queue inside | 5432, this machine only |

Workers need no port: nothing calls them, they take jobs from the queue. To run two workers in their own containers:

```bash
RUN_WORKER=false docker compose --profile scaled up --build --scale worker=2
```

That gives four containers: `db`, `app` (API only) and two `worker`. Give Docker 10 GB of memory for this.

### The two demo keys

Every request needs a key. `API_KEYS` in `.env` says which keys exist and what each may do:

| Key | Role | Can do |
|---|---|---|
| `demo-viewer` | `viewer` | Upload, and see results with personal data hidden |
| `demo-rehydrator` | `rehydrator` | The same, and see the original values. Every view is audited |

The keys are only names we chose. Replace them with long random values before any real use.

### Other options

- **A real LLM:** the default is an offline mock. `.env.example` has examples for Gemini, OpenAI, Ollama and others.
- **Without Docker:** install [uv](https://docs.astral.sh/uv/) and Tesseract, then run the commands below. Documents stay in memory only.

  ```bash
  uv sync
  cp .env.example .env
  uv run uvicorn app.main:create_app --factory --port 8000
  ```

- **Tests:** `uv run pytest -q`. Five tests need PostgreSQL: start it with `docker compose up -d db` and set
  `TEST_DATABASE_URL=postgresql://parser:parser@localhost:5432/parser`.
- **Accuracy and leak checks:** the commands are in [EVALUATION.md](docs/EVALUATION.md#8-run-it-yourself).
- **More settings** (upload size, retention, worker threads): [`config.py`](app/core/config.py).

---

## API

**Upload.** The answer comes back at once, and the work happens in the background.

```bash
curl -X POST http://localhost:8000/documents \
  -H "X-API-Key: demo-viewer" \
  -F "file=@samples/bescom_print_style.pdf"
```
```json
{"document_id": "2c8d3f6a-1b42-4c8d-9b3e-52f8c7a90123", "status": "QUEUED"}
```

**Get the result.**

```bash
curl http://localhost:8000/documents/2c8d3f6a-1b42-4c8d-9b3e-52f8c7a90123 \
  -H "X-API-Key: demo-viewer"
```
```json
{
  "document_id": "2c8d3f6a-1b42-4c8d-9b3e-52f8c7a90123",
  "status": "DONE",
  "result": {
    "document_type": "EB_BILL",
    "sensitivity_level": "CONFIDENTIAL",
    "extracted_fields": {
      "board_name": "BESCOM",
      "consumer_number": "<ACCOUNT_NUMBER_1>",
      "consumer_name": "<PERSON_1>",
      "service_address": null,
      "due_date": "2026-12-15",
      "units_consumed": "164",
      "total_amount": "1554.63"
    },
    "field_confidence": {
      "consumer_name": {"confidence": 0.95, "source": "deterministic"}
    },
    "warnings": ["service_address: not found"],
    "redacted_text": null
  }
}
```

This is shortened: the real answer has every field, the validation errors, the redaction counts and each processing step.

**Two switches on the same address:**

| Add to the address | What you get | Who |
|---|---|---|
| nothing | Fields with tokens | Any key |
| `?include=text` | Also the full text, with tokens | Any key |
| `?rehydrate=true` | Fields with the **real values** | `rehydrator` only |
| `?rehydrate=true&include=text` | Fields and full text with the **real values** | `rehydrator` only |

Aadhaar stays masked in all four.

**Other addresses**

| Request | Use |
|---|---|
| `GET /documents` | List documents |
| `GET /documents/{id}/redacted` | Download the redacted PDF |
| `POST /documents/{id}/retry` | Try a failed document again |
| `GET /metrics` | Counts by status, type and level |
| `GET /health`, `GET /ready` | Is it alive, is it ready (no key needed) |

---

## Speed and cost

A 1-page digital bill takes about 1 second and a 5-page scan about 6.5 seconds on a laptop, mostly OCR. Most documents need no LLM
call and cost nothing; a public notice or an incomplete bill costs about $0.0001–$0.0004 (estimate). Details are in
[EVALUATION.md](docs/EVALUATION.md#6-speed).

## Assumptions and limitations

- Deeds are `RESTRICTED`: local rules read them, and they never go to an external LLM.
- A type we do not know becomes `UNKNOWN`, and none of its text is released.
- OCR is English only. Blurry or sideways pages lose most fields.
- Two partial address leaks remain in our 17 test scans and photos: [what still fails](docs/EVALUATION.md#5-what-still-fails).

The full list is in [ASSUMPTIONS.md](docs/ASSUMPTIONS.md).
