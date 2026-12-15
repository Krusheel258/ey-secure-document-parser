# Design

The architecture in short, where personal data goes, the threats, the trade-offs, and the path to a million documents a month.
Detailed diagrams are in [`ARCHITECTURE.md`](ARCHITECTURE.md); the reason for each choice is in [`DECISIONS.md`](DECISIONS.md).

## 1. Architecture

![System: client, API, worker, Postgres, file store, LLM gateway, external LLM](diagrams/1-system-containers.svg)

One Python codebase (FastAPI + Pydantic) runs as two kinds of process.

- **API:** checks the API key, the file size and the real file type, encrypts the file, queues the document id and answers
  `202`. The same bytes always get the same document id.
- **Worker:** takes one document id from the queue and runs the whole pipeline in memory: read → classify → extract → hide
  personal data → decide the sensitivity → ask the LLM if allowed → redact the file.
- **PostgreSQL:** documents, token vault, audit events, LLM call log and the job queue (pgmq extension).
- **LLM gateway:** a module in the worker, and the only code that may call an LLM. A test enforces this.

## 2. Where personal data goes

```mermaid
flowchart LR
    file["Uploaded file"] -->|encrypt| store[("File store")]
    store -->|decrypt in memory| worker["Worker"]
    worker -->|real values, encrypted| vault[("Token vault")]
    worker -->|tokens and masks| result["Result and redacted file"]
    worker -->|"tokens, or raw text if PUBLIC"| gateway{"LLM gateway"}
    gateway -->|passes the scan| llm["External LLM"]

    classDef raw fill:#ffe3e3,stroke:#c92a2a,color:#1e1e1e
    classDef safe fill:#d3f9d8,stroke:#2b8a3e,color:#1e1e1e
    class file,store,worker,vault raw
    class gateway,result,llm safe
```

Red holds real personal data. Green never should.

| Place | Real values? | Protection |
|---|---|---|
| Upload request | Yes, briefly | Never logged. The filename is dropped, because names like `Ramesh_Aadhaar.pdf` are personal data |
| File store | Yes | AES-256-GCM. The document id is bound to the file, so files cannot be swapped |
| Worker memory | Yes | Never written out. Errors store only the exception type |
| Token vault | Yes, except Aadhaar | One key per document, wrapped by the master key and deleted at retention |
| Result, redacted file, API default | No | Tokens or masks. The redacted file is read again before it is kept |
| Logs, metrics, LLM call log | No | Ids, counts and a hash of the prompt |
| External LLM | No | `PUBLIC` with nothing personal: raw text. `INTERNAL` and `CONFIDENTIAL`: tokens only. `RESTRICTED` and `UNKNOWN`: no call |

## 3. Threat model

| Threat | What we do |
|---|---|
| **An extractor forgets to hide a field** | A last pass hides personal data in every field before anything is stored or sent |
| **A detector misses personal data** | Each type lists what it must contain (a bill: name, address, consumer number). If one is missing, there is no LLM call, no full text and no redacted file. `UNKNOWN` documents never release text |
| **Personal data reaches the LLM** | One gateway. It checks the level, scans the final prompt and stops on any finding |
| **The document tells the LLM what to do** | Document text is marked as data, replies must match a strict schema, and replies are scanned too |
| **Redaction that only covers the text** | Text is deleted from digital PDFs, scans are flattened to pixels, metadata is removed, and the result is read again with OCR |
| **Harmful uploads** | Real file type checked, size limited while streaming, limits on pages, image pixels and unzipped DOCX size |
| **Stolen database or misuse of originals** | The master key is not in the database. Only the `rehydrator` role sees originals, and every view is audited |

**Known gap:** vault keys and encrypted values share one database, so they share backups. Complete erasure needs the keys in a
separate key service (KMS).

**DPDP Act, 2023**

- **Purpose limitation:** filenames are dropped at upload, and only an allowed role sees real values, with an audit record.
- **Data minimisation:** spreadsheets, deeds and complete bills never use an LLM. Others send tokens, unless the document is
  public and has no personal data.
- **Storage limitation:** files, vault entries and results are deleted after `RETENTION_DAYS` (30 by default).
- **Aadhaar:** all 12 digits are masked, never stored in the vault, and stay masked on rehydrate.

## 4. Adding to it

- **A new electricity board:** one entry under `boards:` in
  [`electricity_bill/rules.yaml`](../app/processing/extraction/electricity_bill/rules.yaml). No Python.
- **A new document type:** a `DocumentType` value, one YAML file of classification terms, its expected personal data in
  `sensitivity.yaml`, an extractor, and one line in `pipeline.TYPES`.
- **A new LLM vendor:** environment variables only, for any OpenAI-compatible endpoint.
- **Regional languages:** install the Tesseract language packs and choose the language per page or board. For dense deeds,
  compare Surya and IndicOCR first. Not built.

## 5. Trade-offs

| Today | Why | In production |
|---|---|---|
| One worker handles a whole document | Raw text is never stored between stages | Same design, more workers |
| The LLM gateway is a module in the worker | About 1–2 LLM calls a second does not need a service | Its own service, the only one with internet access, holding vendor keys and quotas |
| Deeds are read by rules only | `RESTRICTED` text may not leave | A self-hosted model behind the same gateway for messy scans |
| Vault, keys and queue in one Postgres; files on local disk | Starts with one command | Files in S3 or Blob, keys in a KMS |
| The queue is the pgmq extension | Nothing extra to run, and it works like SQS | Managed Postgres may not offer it: use SQS behind the `JobQueue` protocol |
| API keys mapped to two roles | Enough to show the access rules | Company login (OIDC) |
| Labels must match exactly | Predictable and easy to explain | Fuzzy matching for noisy scans |
| `schema.sql` is safe to run again | One table set, no history yet | Alembic migrations |

## 6. Scaling to 1 million documents a month

- **Load:** 1,000,000 / 30 days ≈ 33,000 a day ≈ **0.4 documents a second**, or about **2 a second** at a 5× peak.
- **Work per document:** with half digital and half scanned at 3 pages each, about **2.5 seconds** (measured: 1.2 s for a
  3-page digital deed, 1.3 s per scanned page).
- **Workers:** 2 × 2.5 = 5 busy at peak, so **8 workers** leave some spare room. Each needs about 3 GB of memory while starting
  and 1.5 GB after, because it loads its own language model. The API needs 2–3 small copies.
- **Bottleneck:** OCR and the name model, so add workers. The queue is far from its limit at 2 jobs a second.
- **Storage:** 30-day retention keeps about 1 million rows, and roughly 1 TB of files at 1 MB each, in object storage.
- **LLM:** only notices and incomplete bills need a call, so about 1–2 a second at peak, with backoff on rate limits.

These are estimates from single-document timings. The next step is a load test with several workers.
