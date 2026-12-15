# Architecture & Design — EY Secure Document Parser

## 1. System Architecture

![Architecture](diagrams/1-system-containers.svg)

More diagrams (request sequence, PII zones, classification, job states, data model): [`docs/ARCHITECTURE.md`](ARCHITECTURE.md).

The service is a **modular monolith** in Python 3.14 + FastAPI + Pydantic, organized with strict inward dependency boundaries:

- **API (`app/api/`)**: HTTP boundary, `X-API-Key` timing-safe authentication (`secrets.compare_digest`), `X-Request-ID` correlation, OWASP security headers (`Cache-Control: no-store` on `/documents*`), `Content-Length` + chunked-stream upload size caps, and centralized `DomainError` → HTTP status mapping.
- **Service (`app/services/document_service.py`)**: Use cases (`upload`, `get`, `list_documents`, `rehydrated`, `retry`, `delete_expired` (deletion is by retention only, per the brief)). Validates magic bytes (`_validate_content`), hashes content (`SHA-256`) for idempotency, enforces RBAC audit logging on rehydration, and rolls back orphaned records on enqueue failure.
- **Domain (`app/domain/`)**: Pure stdlib entities and enums (`Status`, `DocumentType`, `SensitivityLevel`, `Document`, `DomainError`). Zero framework or storage imports (enforced by AST test).
- **Core (`app/core/`)**: `Settings` configuration ([config.py](../app/core/config.py)), strict YAML `Rules` loader ([rules.py](../app/core/rules.py)), and shared runtime wiring ([bootstrap.py](../app/core/bootstrap.py)) used by both `app.main` and `app.worker`.
- **Storage & Queueing (`app/storage/`)**: `Protocol` interfaces (`protocols.py`), HKDF/AES-GCM crypto primitives (`crypto.py`), AES-256-GCM local encrypted blob storage (`file_store.py`), in-memory adapters (`memory.py`), and PostgreSQL adapters (`postgres/`: `pool.py`, `repository.py`, `vault.py`, `queue.py` on the [pgmq](https://github.com/pgmq/pgmq) extension: visibility timeout, delayed retries, and a `NOTIFY` that wakes waiting workers, and `schema.sql`).
- **Processing (`app/processing/`)**: Background worker (`ProcessingWorker` in-process or standalone `python -m app.worker`) executing `pipeline.py` top to bottom across independent packages: `reading/`, `classification/`, `extraction/`, `privacy/`, and `llm/`.

```mermaid
flowchart LR
    C["Client / API Key"] -->|"POST /documents"| API["FastAPI Boundary<br/>(Magic Bytes, Size Cap, SHA-256)"]
    API -->|"AES-GCM (HKDF file key)"| FS["Encrypted FileStore"]
    API -->|"Enqueue doc_id"| Q["JobQueue<br/>(pgmq in Postgres)"]
    Q --> W["Worker Process / Thread"]
    W -->|"Decrypt in RAM"| R["1. Reader & OCR<br/>(PyMuPDF + Tesseract w/ Backoff)"]
    R --> CL["2. Local Classifier<br/>(Signals + Ambiguity Margin)"]
    CL --> EX["3. Deterministic / Rule Extractors<br/>(Tables, EB Bills, Sale Deeds, Notices)"]
    EX --> PII["4. PII Engine & Redaction<br/>(Presidio + trf NER + Context Rules)"]
    PII --> SENS["5. Sensitivity Classifier<br/>(max(Found, Expected, Floor))"]
    SENS -->|"Tokens -> AES-GCM DEK"| V["Token Vault<br/>(Keys / Ciphertexts Apart)"]
    SENS -->|"PDF Pixel Scrub + Re-OCR Verify"| RPDF["Redacted PDF"]
    SENS -->|"PUBLIC/INTERNAL/CONFIDENTIAL only"| GW["6. LLM Gateway<br/>(Policy -> Spotlight -> Pre-scan -> Schema -> Response-scan)"]
    GW <-->|"HTTPS (Redacted or Raw PUBLIC)"| LLM["External / Local LLM"]
    GW --> VAL["7. Re-validate & ProcessingResult"]
    VAL --> DB["Postgres (Redacted JSONB + llm_calls + audit_events)"]
```

---

## 2. PII Data Flow (Trusted vs. Untrusted Zone)

| Zone / Component | Data Present | Protection Mechanism |
|---|---|---|
| **Ingest & FileStore** | Raw uploaded bytes (no original filename kept) | Filename discarded (`Ramesh_Aadhaar.pdf` never stored or logged); AES-256-GCM encrypted at rest under HKDF `file-store` subkey + `file:<id>` AAD. |
| **Worker Memory** | Decrypted text, word boxes, `Tokens` map | Lives only in process RAM during execution; exceptions store `type(e).__name__` only, never message strings or tracebacks. |
| **Token Vault (`vault_keys`, `vault_ciphertexts`)** | Token → original mapping (excluding Aadhaar) | Envelope encryption: per-document random 256-bit DEK wrapped by HKDF `vault` subkey, `doc_id` bound as AAD, configurable `RETENTION_DAYS` expiry. **Aadhaar is never vaulted.** |
| **Database (`documents.result`) & API Default** | Extracted fields with `<TYPE_n>` tokens or `XXXX` masks | Exit-enforced `redact_strings()` sweeps all extracted fields and table headers before persistence; `apply_level()` enforces level overrides (`RESTRICTED` masks PAN). |
| **Redacted PDF (`/redacted`)** | Redacted digital text / flattened scan pixels | Digital pages use PyMuPDF object deletion + blank embedded images (QR/signatures); scans flatten to pixels; `scrub()` + `garbage=4`; post-verified via re-OCR (fail closed). |
| **External LLM (Untrusted Zone)** | `PUBLIC`: raw (if clean); `INTERNAL`/`CONFIDENTIAL`: tokens only; `RESTRICTED`/`UNKNOWN`: **nothing leaves** | Single `LlmGateway`: policy gate → `<document>` spotlighting + tag defusal → fail-closed pre-send scan → strict `extra="forbid"` Pydantic output → post-response PII scan → hash-only `llm_calls` log. |

---

## 3. Threat Model & Mitigations

| Threat | Vector | Mitigation in Code |
|---|---|---|
| **Raw PII sent to external LLM** | Extractor forgets to mask a field, or document misclassified as `PUBLIC` | Exit pass (`pii.redact_strings`) redacts all fields/headers; sensitivity uses `max(found, type_expected, floor)`; `LlmGateway` is the sole LLM door (AST test enforced) and runs fail-closed `pii_scan` even on `PUBLIC` (`raw`) prompts. |
| **A detector misses PII** | Unusual layout or OCR splits a label from its value, so a name is never tagged | A type's expected PII (bill: name, address, consumer no.; deed: PAN, Aadhaar, names) that no detector found = a likely miss: no LLM call, no redacted file or full text, a warning (`sensitivity.missing_expected`). An `UNKNOWN` document has nothing to check against, so it never releases full text or a redacted file either. The level is also raised to the type's expected minimum. |
| **LLM echoes PII or obeys injected instructions** | Malicious text inside deed/notice (`"Ignore previous instructions..."`) | `injection.py` flags phrases and defuses `</document>` tags; schemas forbid extra fields and enforce strict types (`Decimal`, `date`, `max_length`); non-`PUBLIC` replies are scanned by `presend_scan` (`blocked_response_scan`). |
| **Incomplete PDF redaction / hidden data** | Black overlay boxes leaving selectable text, copier OCR layer, EXIF GPS, QR codes | Digital pages delete underlying PDF objects + blank embedded images; pages ≥ 50% image are treated as scans and flattened to pixels; `out.scrub()` removes metadata/links/annots/forms; output is re-OCR'd and discarded if any PII survives. |
| **Hostile uploads / DoS** | Spoofed extensions, chunked gigabyte streams, PNG decompression bombs, zip bombs | `_validate_content` verifies magic bytes; middleware caps both `Content-Length` and chunked request streams; `reader.to_pdf` rejects >50 MP images before decoding and >100 pages; `docx.py` caps `word/document.xml` at 20 MB. |
| **Vault / DB compromise & rehydration abuse** | Row swapping, brute-forced API keys, un-audited PII views | `doc_id` AAD prevents ciphertext swapping; `secrets.compare_digest` checks keys; `?rehydrate=true` requires `rehydrator` role and writes `audit_events` (`role:sha256(key)[:12]`) inside `DocumentService`. |
| **Crypto-shredding limit on Postgres** | `vault_keys` and `vault_ciphertexts` in the same DB share backups | Documented explicitly (`app/storage/postgres/vault.py`): true cryptographic erasure across backups requires separating keys into a KMS/HSM or dedicated key DB with zero-retention backups. |

---

## 4. Key Design Decisions & Extensibility

- **Why Local Rule-Based Classification (`classification/`):** Sensitivity must be known *before* calling an external LLM, making an external LLM classifier circular. `ClassificationPipeline` combines whole-word keyword signals, negative terms, heading bonus, and layout density priors with an `ambiguity_margin` (15/15 on eval cases, 0 ms network latency), exposing a `Classifier` `Protocol` seam (`runs_locally=True` enforced) for a future local TF-IDF/SetFit model triggered by `needs_fallback` logs.
- **Adding a New Electricity Board:** Value-first extraction (`electricity_bill/extractor.py`) locates typed values via an isolated Presidio `AnalyzerEngine` and assigns fields via label proximity (same-line or column-aligned header above). Supporting a new board (e.g., `MSEDCL`, `TSSPDCL`) requires **one entry under `boards:`** in `app/processing/extraction/electricity_bill/rules.yaml` — zero brand-named files and zero Python edits.
- **Adding a New Document Type (e.g., Property Tax Receipt):** (1) Add `PROPERTY_TAX_RECEIPT` to `DocumentType` ([document.py](../app/domain/document.py)), (2) add `classification/types/property_tax_receipt.yaml`, (3) add `expected` PII list in `sensitivity.yaml`, (4) write `extraction/property_tax/extractor.py`, and (5) register one `TypeSpec` entry in `pipeline.TYPES`.
- **Regional Language OCR (Tamil, Kannada, Marathi, Hindi, Telugu):** Today `ocr.py` runs `tesseract-ocr-eng` after projection-profile deskewing (`±3°`) and A4 width normalization (`layout.py`). Supporting regional scripts requires installing `tesseract-ocr-{tam,kan,mar,hin,tel}`, adding a lightweight Unicode script detector or board-hinted language param (`lang="eng+kan"`), and switching dense multi-column regional deeds from Tesseract to **Surya** or **IndicOCR** for mixed-script accuracy.

---

## 5. Trade-offs & Future Improvements

| Trade-off Today | Why Chosen | Production Improvement |
|---|---|---|
| **Whole-document worker (`A` / `B`) vs. staged queues (`C`)** | Keeping raw text strictly in process RAM avoids persisting unredacted intermediate text across stages. | Run `N` horizontal worker containers (`python -m app.worker` + `RUN_WORKER=false` on API replicas) sharing one pgmq queue in Postgres. |
| **LLM gateway is a module inside the worker, not its own service** | At ~1–2 LLM calls/s one in-process module is enough; the one-door rule is enforced by an AST test and `Provider` is already the seam. | Run the gateway as its own service and the only container with internet egress: workers get no outbound network, vendor keys live only in the gateway, and quotas, failover and the `llm_calls` audit are central. It needs its own copy of the PII models for the pre-send scan. Steps: wrap `LlmGateway.run()` in FastAPI, give workers an HTTP client with the same signature, block worker egress. |
| **Rule-based Sale Deed extraction** | Deeds are `RESTRICTED` (cannot go to an external LLM) and rule extraction is deterministic and zero-cost. | Add a self-hosted **Ollama / vLLM** (`Qwen2.5` / `Llama-3`) adapter via `LLM_BASE_URL` on a `"local"` gateway route for messy multi-page scanned deeds. |
| **Single Postgres DB for vault keys + ciphertexts + `LocalFileStore`** | Meets one-command `docker compose up` with zero external dependencies. | Move files to S3/GCS behind `FileStore`, wrap DEKs with AWS KMS / HashiCorp Vault, and derive per-file DEKs in `FileStore`. |
| **`en_core_web_trf` + regex/context rules** | Won our bake-off (95.8% recall, 97.9% precision, 154 ms/page) without custom training. | Plug in `knowledgator/gliner-pii-base-v1.0` for unseen Indian entity types, expand real-document eval sets, and add Alembic migrations + Prometheus text metrics. |
| **Static API keys → role (`API_KEYS` env)** | Two roles (reader, rehydrator) and an audit trail are enough to prove the access model. | OIDC / JWT from the company identity provider; keys rotate without a redeploy. |
| **Exact whole-word matching for labels and type terms** | Predictable and explainable; text-layer PDFs read exactly. | An OCR-tolerant (fuzzy) matcher behind the same term-matching helper for noisy scans. |
| **Places stay readable in fields** | A bare place ("Tambaram" registrar office) is not personal data. | A name NER mistyped as a place stays readable as a whole field: record which detector typed a value and re-check one-word places. |
| **Unclassified → UNKNOWN → RESTRICTED (no LLM)** | Fail closed: a document we cannot type never leaves. | Phase 2: a local offline classifier stage, used only for documents the rules left unclassified, above its own confidence floor. |

---

## 6. Scaling to ~1 Million Documents / Month

- **Traffic Profile:** `1,000,000 / 30 days ≈ 33,333 docs/day ≈ 0.39 docs/s average`. Assuming a `5×` business-hours peak: **`~2.0 docs/s`**.
- **Compute Capacity (Measured):** On a single CPU core, 3-page digital deeds take **`1.29 s`**, 1-page digital bills **`~0.75 s`**, and 5-page scanned PDFs **`5.99 s`** (`1.20 s/page`: `2.44 s` OCR + `1.50 s` NLP + `2.05 s` redaction/re-OCR). Assuming a 50/50 digital/scan mix averaging 3 pages (~`2.3 CPU-s/doc`):
  - Average load: `0.39 × 2.3 ≈ 0.9 CPU cores`
  - Peak load (`5×`): `2.0 × 2.3 ≈ 4.6 CPU cores`
  - **Fleet:** `3` stateless API replicas (`RUN_WORKER=false`) + **`6–8` worker containers** (`python -m app.worker`, 1–2 processes per container to avoid GIL contention in OCR/PyTorch) comfortably absorb peak load with ~40% headroom. No Kafka or Kubernetes cluster is required at this scale.
- **Database & Storage:** `33k rows/day` with 30-day retention holds `~1M` active document rows in Postgres (well within a single primary + read replica). At `~1 MB/doc` (encrypted original + redacted PDF), 30-day active object storage is `~1 TB` on S3/Blob behind `FileStore`.
- **LLM Rate Limits:** Structured files and digital/scanned EB bills with complete rule extraction make **0 LLM calls**; only notices and partial bills call the gateway (`~1–2 req/s` peak), well inside standard vendor quotas with exponential backoff (`1s / 2s / 4s`).
