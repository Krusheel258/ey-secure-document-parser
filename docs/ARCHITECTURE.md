# Architecture

This page shows how the service is put together, with diagrams. [`../DESIGN.md`](../DESIGN.md) covers the
threat model, trade-offs and scaling. Every diagram below renders on GitHub. The editable sources are
in [`architecture.drawio`](architecture.drawio).

## 1. The whole system

![Architecture: ingestion → classification → extraction → redaction → LLM gateway → validation → storage](architecture.svg)

It is one codebase and one image, run as two processes: the **API** and the **worker**. **PostgreSQL** holds every store
and also serves as the job queue. Without `DATABASE_URL`, everything runs in memory for local development and tests.

## 2. One upload, end to end

```mermaid
sequenceDiagram
    autonumber
    actor U as Client (UI / Swagger / curl)
    participant API as FastAPI
    participant S as DocumentService
    participant FS as Encrypted FileStore
    participant DB as Postgres (documents · jobs)
    participant W as Worker
    participant V as Token Vault
    participant G as LLM Gateway
    participant L as External LLM

    U->>API: POST /documents (X-API-Key, file)
    API->>API: key check · body limit · extension allow-list
    API->>S: upload(bytes)
    S->>S: magic bytes · SHA-256 (same bytes → same id)
    S->>FS: AES-GCM encrypt original (AAD file:id)
    S->>DB: insert QUEUED + enqueue job
    API-->>U: 202 {document_id, status: QUEUED}

    W->>DB: claim job (FOR UPDATE SKIP LOCKED)
    W->>FS: decrypt in memory
    W->>W: read (text layer / OCR) → classify (local) → extract
    W->>W: detect PII → tokens / masks → sensitivity level
    W->>V: store token → original (encrypted, never Aadhaar)
    W->>FS: redacted PDF, verified by re-reading it
    alt level allows a call and the type needs one
        W->>G: redacted text (raw only if PUBLIC)
        G->>G: policy · spotlight · pre-send PII scan
        G->>L: prompt
        L-->>G: JSON
        G->>G: schema (extra=forbid) · response PII scan · log hash only
        G-->>W: validated fields or fail closed
    end
    W->>DB: DONE + redacted result + confidence/source per field

    U->>API: GET /documents/{id}
    API-->>U: tokens (default)
    U->>API: GET /documents/{id}?rehydrate=true
    API->>V: rehydrator role only, writes an audit event
    API-->>U: originals (Aadhaar stays masked)
```

## 3. Where PII exists and where it does not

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

## 4. Sensitivity decides the LLM route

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

## 5. Classification: local, staged, fails closed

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

## 6. Job lifecycle

```mermaid
stateDiagram-v2
    [*] --> QUEUED: upload (new bytes)
    QUEUED --> PROCESSING: worker claims (SKIP LOCKED)
    PROCESSING --> DONE: pipeline ok
    PROCESSING --> FAILED: error (type name only)
    PROCESSING --> QUEUED: transient error, backoff
    FAILED --> QUEUED: POST /retry (conditional UPDATE … WHERE status='FAILED')
    DONE --> [*]: retention sweep
    FAILED --> [*]: retention sweep
```

## 7. Data model (Postgres)

```mermaid
erDiagram
    documents ||--o| vault_keys : "wrapped per-document key"
    documents ||--o| vault_ciphertexts : "encrypted token map"
    documents ||--o| jobs : "pending work"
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
    jobs {
      text doc_id PK
      timestamptz available_at "backoff"
      timestamptz claimed_at
      int attempts
    }
    llm_calls {
      text doc_id
      text step
      text route
      text prompt_sha256 "never the text"
      text outcome
    }
    audit_events {
      text doc_id
      text event
      text actor "role and key hash"
    }
```

Source: [`app/storage/postgres/schema.sql`](../app/storage/postgres/schema.sql) (only the privacy-relevant columns are shown). Keys and ciphertexts are in separate tables, so deleting a key makes its ciphertext unreadable.

## 8. Code map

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
| `processing/llm/` | gateway, policy, prompts, schemas, providers | `gateway.py` |
| `app/storage/` | protocols + in-memory and Postgres adapters, crypto | `protocols.py` |
| `eval/` | accuracy, PII precision/recall, classifier, NER bake-off | `run_eval.py` |

Tests check the boundaries: only `processing/llm/` may make network calls to an LLM (an AST test), `domain/` imports no
framework, and a spy provider asserts that no sensitive value reaches any outgoing prompt.
