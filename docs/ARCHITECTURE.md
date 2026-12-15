# Architecture

How the service is put together: the high-level design (containers and the trust boundary), then the low-level
design (worker components, one document's sequence, the contracts and strategies, PII zones, states, data model).
[`DESIGN.md`](DESIGN.md) covers the threat model, trade-offs and scaling.

## High-level design (HLD)

### 1. System containers

![System containers: client, API, worker, Postgres, file store, LLM gateway, external LLM](diagrams/1-system-containers.svg)

This is the C4 container view: what runs, where data is kept, and the trust boundary. It is one codebase and one image,
run as two kinds of process: the **API** and the **worker**, each scaled by adding processes. **PostgreSQL** holds the
documents, the job queue and the vault. Only the **LLM gateway** talks to anything outside the trusted zone. Without
`DATABASE_URL`, the stores run in memory for local development and tests.

**Production change:** the LLM gateway is a module inside the worker today. In production it becomes its own service and
the only container allowed to reach the internet, holding the vendor keys, quotas and the call audit (see DESIGN.md
trade-offs). The `LlmGateway.run()` / `Provider` seam makes that a wrapper, not a rewrite.

## Low-level design (LLD)

### 2. Worker components

![Worker components: ProcessingWorker, pipeline.py and its modules, gateway, provider](diagrams/2-worker-components.svg)

This is the C4 component view inside the worker process. `pipeline.py` calls each module in the numbered order. The
`ProcessingWorker` alone writes the results: the vault, the redacted file and the record. Raw text never leaves this process.

### 3. One document, end to end

![Sequence: upload, process in worker memory, read back with rehydrate](diagrams/3-document-sequence.svg)

### 4. Contracts and strategies

The service, the worker and the pipeline depend only on protocols (`typing.Protocol`). Storage and the
LLM provider are chosen from the settings in [`app/core/bootstrap.py`](../app/core/bootstrap.py); the classifier stages are
listed in [`classifier.py`](../app/processing/classification/classifier.py).

| Protocol | In production | Alternative |
|---|---|---|
| `DocumentRepository` | `PostgresDocumentRepository` | `InMemoryDocumentRepository` (tests) |
| `JobQueue` | `PgmqJobQueue` | `InMemoryJobQueue` (tests) |
| `Vault` | `PostgresVault` | `InMemoryVault` (tests) |
| `FileStore` | `LocalFileStore` (encrypted files) | object storage, not built |
| `Provider` | `ChatCompletionsProvider` (any OpenAI-compatible endpoint) | `MockProvider` (offline default) |
| `Classifier` | `RuleClassifier`, scored by `KeywordSignal`, `HeadingSignal` and `LayoutSignal` | a local model stage, not built; a stage that does not run locally is refused at start-up |

The editable Excalidraw sources of diagrams 1 to 3 are in [`diagrams/src/`](diagrams/src).

### 5. Where PII exists and where it does not

```mermaid
flowchart LR
    subgraph T["TRUSTED ZONE"]
      direction LR
      up["Upload bytes<br/>(raw, in request memory)"] --> enc["FileStore<br/>AES-256-GCM"]
      enc --> ram["Worker memory<br/>raw text · word boxes"]
      ram --> vault["Vault<br/>token → original<br/>encrypted, per-doc key"]
      ram --> red["Redacted text + fields<br/>tokens / masks only"]
      red --> db["documents.result<br/>no raw PII"]
      red --> pdf["Redacted PDF<br/>verified by re-OCR"]
      logs["Logs · metrics · llm_calls<br/>ids, counts, SHA-256 only"]
    end
    subgraph X["UNTRUSTED ZONE"]
      llm["External LLM"]
    end
    red -- "INTERNAL / CONFIDENTIAL:<br/>tokens only" --> gw{"LLM Gateway<br/>pre-send scan"}
    ram -- "PUBLIC with no PII:<br/>raw text" --> gw
    gw --> llm
    ram -.->|"RESTRICTED / UNKNOWN"| stop["no external call"]
    style T fill:#f0fdf4,stroke:#16a34a
    style X fill:#fef2f2,stroke:#dc2626
```

| Place | Raw PII? | Protection |
|---|---|---|
| Upload request | yes, briefly | never logged; the filename is dropped |
| FileStore | yes | AES-256-GCM, HKDF subkey, AAD binds the file to its id |
| Worker memory | yes | never written out; errors keep only the exception type |
| Token vault | yes, except Aadhaar | envelope encryption; per-document key; deleted at retention |
| `documents.result`, API default, redacted PDF | **no** | tokens / masks; the PDF is re-read before it is kept |
| Logs, metrics, `llm_calls` | **no** | ids, counts, prompt SHA-256 |
| External LLM | **no** (tokens), or raw text of a PUBLIC doc with no PII | gateway policy + pre-send and response scans |

### 6. Sensitivity decides the LLM route

```mermaid
flowchart TD
    A["PII found in the text"] --> M{"max(found, expected for type)"}
    B["PII expected for the type<br/>(sensitivity.yaml)"] --> M
    M -->|"Aadhaar / PAN"| R["RESTRICTED"]
    M -->|"phone, email, account, consumer no."| C["CONFIDENTIAL"]
    M -->|"names only"| I["INTERNAL"]
    M -->|"nothing"| P["PUBLIC"]
    U["UNKNOWN type"] --> R
    R --> N["no LLM call<br/>(local rules only)"]
    C --> T["tokens only"]
    I --> T
    P --> W["raw text<br/>(still pre-scanned)"]
```

### 7. Classification: local, staged, fails closed

```mermaid
flowchart LR
    t["page text + layout"] --> k["KeywordSignal<br/>anchor / supporting / negative terms"]
    t --> h["HeadingSignal<br/>title in first lines"]
    t --> l["LayoutSignal<br/>density priors"]
    k & h & l --> s["score per type<br/>(types/*.yaml)"]
    s --> d{"best ≥ threshold<br/>and margin over 2nd?"}
    d -->|yes| ty["EB_BILL · SALE_DEED · PUBLIC_NOTICE"]
    d -->|no| un["UNKNOWN → RESTRICTED"]
```

Structured files (CSV, XLSX, JSON) are typed by their extension. No LLM is used for classification: the sensitivity level must
be known before any external call, so asking an LLM first would be circular.

### 8. Job lifecycle

```mermaid
stateDiagram-v2
    [*] --> QUEUED: upload (new bytes)
    QUEUED --> PROCESSING: worker reads the message (pgmq)
    PROCESSING --> DONE: pipeline ok
    PROCESSING --> FAILED: error (type name only)
    PROCESSING --> QUEUED: transient error, backoff
    FAILED --> QUEUED: POST /retry (conditional UPDATE … WHERE status='FAILED')
    DONE --> [*]: retention sweep
    FAILED --> [*]: retention sweep
```

### 9. Data model (Postgres)

```mermaid
erDiagram
    documents ||--o| vault_keys : "wrapped per-document key"
    documents ||--o| vault_ciphertexts : "encrypted token map"
    documents ||--o{ pgmq_q_documents : "pending work"
    documents ||--o{ llm_calls : "gateway calls"
    documents ||--o{ audit_events : "rehydrate, retry, retention delete"
    documents {
      text id PK
      text sha256 UK "same bytes, same id"
      text status "QUEUED PROCESSING DONE FAILED"
      jsonb result "type, level, redacted fields"
      text error "exception type only"
    }
    vault_keys {
      text doc_id PK
      bytea wrapped_key
      timestamptz expires_at
    }
    vault_ciphertexts {
      text doc_id PK
      bytea ciphertext
    }
    pgmq_q_documents {
      bigint msg_id PK
      jsonb message "document id only"
      timestamptz vt "hidden from other workers until"
      int read_ct "attempts"
    }
    llm_calls {
      text doc_id
      text step
      text route
      text prompt_sha256 "never the text"
      text outcome
      jsonb trace "every step with timing, never the text"
    }
    audit_events {
      text doc_id
      text event
      text actor "role and key hash"
    }
```

Source: [`app/storage/postgres/schema.sql`](../app/storage/postgres/schema.sql) (only the privacy-relevant columns are shown). `pgmq.q_documents` is created and owned by the pgmq extension. Keys and ciphertexts are in separate tables, so deleting a key makes its ciphertext unreadable.

## Code map

| Package | Job | Start reading |
|---|---|---|
| `app/api/` | HTTP: auth, body limit, error mapping, routes, UI page | `routes/documents.py` |
| `app/services/` | use cases: upload, get, rehydrate, retry, retention | `document_service.py` |
| `app/domain/` | enums and errors, no framework imports | `document.py` |
| `app/processing/` | the worker and `pipeline.py`, which lists every step top to bottom | `pipeline.py` |
| `processing/reading/` | PDF text layer, OCR, deskew, DOCX, images | `reader.py`, `ocr.py` |
| `processing/classification/` | signals + scoring, one YAML per type | `pipeline.py`, `types/*.yaml` |
| `processing/extraction/` | one folder per type, rules in its `rules.yaml` | `electricity_bill/` |
| `processing/privacy/` | detectors, tokens, redaction policy, sensitivity, PDF redaction | `pii.py`, `redaction.yaml` |
| `processing/llm/` | `gateway.py` (the flow), `guards/` (policy, injection, PII scan), `steps.py` + `steps.yaml` + `prompts/*.yaml` (versioned prompts), `trace.py` (one trace per call), `providers/` | `gateway.py` |
| `app/storage/` | protocols + in-memory and Postgres adapters, crypto | `protocols.py` |
| `eval/` | accuracy, PII precision/recall, classifier, NER bake-off | `run_eval.py` |

Tests check the boundaries: only `processing/llm/` may make network calls to an LLM (an AST test), `domain/` imports no
framework, and a spy provider asserts that no sensitive value reaches any outgoing prompt.
