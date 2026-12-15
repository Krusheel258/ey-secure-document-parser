# Architecture in diagrams

Start with the first two pictures; the rest is detail. [`DESIGN.md`](DESIGN.md) covers the personal-data flow, threats,
trade-offs and scaling.

## 1. The system

![System: client, API, worker, Postgres, file store, LLM gateway, external LLM](diagrams/1-system-containers.svg)

One codebase and one image, run as an **API** process and a **worker** process. Only the **LLM gateway** talks to anything
outside the trusted zone. Without `DATABASE_URL` the stores run in memory, which the tests use.

## 2. Inside the worker

![Worker: the seven pipeline steps and the modules behind them](diagrams/2-worker-components.svg)

`pipeline.py` calls the steps in this order. Raw text never leaves this process.

## 3. One document, start to finish

![Sequence: upload, process in worker memory, read back with rehydrate](diagrams/3-document-sequence.svg)

## 4. Libraries that find and hide personal data

![PyMuPDF, Tesseract and pandas feed Presidio and spaCy; our checks and the anonymizer follow](diagrams/4-privacy-libraries.svg)

**Presidio** runs all the detectors. **spaCy** is one of them and finds names and places. Our own rules cover what Presidio
lacks, such as IFSC codes, survey numbers and addresses. **PyMuPDF** reads the file first and redacts it at the end.

## 5. How the document type is chosen

```mermaid
flowchart LR
    text["Page text"] --> score["Score each type:<br/>key terms, heading, layout"]
    score --> clear{"One clear<br/>winner?"}
    clear -->|yes| type["Bill, deed or notice"]
    clear -->|no| unknown["UNKNOWN<br/>treated as RESTRICTED"]

    classDef good fill:#d3f9d8,stroke:#2b8a3e,color:#1e1e1e
    classDef stop fill:#ffe3e3,stroke:#c92a2a,color:#1e1e1e
    class type good
    class unknown stop
```

This runs on local rules, one YAML file per type. An LLM cannot do it, because the sensitivity must be known before any
text leaves. CSV, XLSX and JSON files skip this step.

## 6. How sensitivity decides what the LLM sees

```mermaid
flowchart LR
    level{"Strictest of:<br/>data found,<br/>data expected<br/>for the type"}
    level -->|"government ID,<br/>or unknown type"| restricted["RESTRICTED"] --> none["No LLM call"]
    level -->|"phone, account, address"| confidential["CONFIDENTIAL"] --> tokens["Tokens only"]
    level -->|"names only"| internal["INTERNAL"] --> tokens
    level -->|"nothing personal"| public["PUBLIC"] --> raw["Raw text"]

    classDef stop fill:#ffe3e3,stroke:#c92a2a,color:#1e1e1e
    classDef good fill:#d3f9d8,stroke:#2b8a3e,color:#1e1e1e
    class restricted,none stop
    class public,raw good
```

A government ID is an Aadhaar, PAN, passport or voter ID number. Whatever the level, the gateway scans the final prompt before sending it.

## 7. Job states

```mermaid
stateDiagram-v2
    direction LR
    [*] --> QUEUED: upload
    QUEUED --> PROCESSING: worker picks it up
    PROCESSING --> DONE: finished
    PROCESSING --> FAILED: bad document, or 3 crashes
    PROCESSING --> QUEUED: worker crashed
    FAILED --> QUEUED: retry
```

A message stays hidden from other workers for 10 minutes while one worker handles it. If that worker dies, the message
appears again. Documents are deleted after `RETENTION_DAYS`.

## 8. Tables

```mermaid
erDiagram
    documents ||--o| vault_keys : "has one key"
    documents ||--o| vault_ciphertexts : "has encrypted values"
    documents ||--o{ llm_calls : "logs"
    documents ||--o{ audit_events : "logs"
    documents {
        text id PK
        text sha256 UK
        text status
        jsonb result "tokens and masks only"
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
    llm_calls {
        text doc_id
        text outcome
        text prompt_sha256 "hash, never the text"
    }
    audit_events {
        text doc_id
        text event
        text actor
    }
```

Main columns only; all of them are in [`schema.sql`](../app/storage/postgres/schema.sql). Keys and encrypted values are in
separate tables, so deleting a key makes its values unreadable. The job queue is a table owned by the pgmq extension; a
message holds only the document id.

## 9. Parts that can be swapped

The service, worker and pipeline depend on protocols (Python's version of an interface).
[`bootstrap.py`](../app/core/bootstrap.py) picks the storage classes and the LLM provider from the settings.

| Protocol | Used in production | Alternative |
|---|---|---|
| `DocumentRepository`, `JobQueue`, `Vault` | `PostgresDocumentRepository`, `PgmqJobQueue`, `PostgresVault` | In-memory versions, for tests |
| `FileStore` | `LocalFileStore` (encrypted files) | S3 or Blob, not built |
| `Provider` (LLM) | `ChatCompletionsProvider`, any OpenAI-compatible endpoint | `MockProvider`, the offline default |
| `Classifier` | `RuleClassifier` | A local model, not built |

## 10. Where to start reading the code

| Folder | Job | First file |
|---|---|---|
| `app/api/` | HTTP routes, API keys, upload limits, UI page | `routes/documents.py` |
| `app/services/` | Upload, get, rehydrate, retry, retention | `document_service.py` |
| `app/processing/` | Worker and the seven steps, top to bottom | `pipeline.py` |
| `app/processing/reading/` | PDF text, OCR, images, DOCX | `reader.py` |
| `app/processing/classification/` | Document type | `pipeline.py`, `types/*.yaml` |
| `app/processing/extraction/` | One folder per document type, plus `tables.py` | `electricity_bill/` |
| `app/processing/privacy/` | Detect, tokenize, redact, sensitivity | `engine.py`, `redactor.py`, `redaction.yaml` |
| `app/processing/llm/` | Gateway, guards, versioned prompts, providers | `gateway.py` |
| `app/storage/` | Protocols, in-memory and Postgres versions, encryption | `protocols.py` |
| `eval/` | Accuracy and leak checks | `run_eval.py` |

The editable Excalidraw files for diagrams 1 to 4 are in [`diagrams/src/`](diagrams/src).
