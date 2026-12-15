# Assumptions and known limitations

The brief says: where something is ambiguous, make a reasonable assumption and document it. This page lists those
assumptions, and then the limitations we know about and measured.

## How we read the brief

| Question | Our reading |
|---|---|
| How the brief's labels map to the 4 levels | "Confidential" → CONFIDENTIAL; "highly confidential" (deeds) → RESTRICTED; "public" → PUBLIC, raised if PII is found |
| What the level describes | The **original** document. Masking does not lower it, so a RESTRICTED document never goes to an external LLM |
| How to compute the level | The stricter of the PII found and the PII expected for the type. Aadhaar/PAN → RESTRICTED; other personal data → CONFIDENTIAL; names only → INTERNAL; none → PUBLIC; UNKNOWN → RESTRICTED |
| Officials named in public documents | Names are personal data → INTERNAL → names are tokenized before the LLM. Raw text is sent only when no personal data is found |
| Document types outside the list (rental deed, EC, other invoices) | UNKNOWN → RESTRICTED: text redacted, no fields, no LLM. HTML is not accepted |
| Which fields are hidden | Every field marked confidential in the brief is tokenized, and so is PII found inside any other field (for example neighbours' names in deed boundaries). Amounts and meter readings stay visible |
| "Redaction" | The umbrella term: masking is irreversible, tokenization is reversible through the vault, removal drops the value. Text sent to an LLM is always token text, never partial masks |
| Aadhaar test data | Synthetic documents use Aadhaar-format numbers that **fail** the Verhoeff checksum, as the brief asks. The detector treats a 12-digit number next to "Aadhaar"/"UID" as Aadhaar whatever its checksum. The positive checksum test uses UIDAI's published sandbox number `9999 4105 7058` |
| Confidence | A 0–1 heuristic from the read method plus validation results. It is not a calibrated probability |
| Missing values | `null`, plus a warning that says why |
| Retention | One `RETENTION_DAYS` covers originals, redacted copies, vault entries and results. Logs hold no PII, so retention does not apply to them |
| Dates | Indian bills and deeds are read day-first; outputs are ISO 8601 |
| Bill totals | A ±₹1 tolerance for rounding; units must match exactly |
| Samples | The brief forbids real personal data, so every test document is synthetic and modelled on public layouts (see [`../samples/README.md`](../samples/README.md)) |

## Known limitations

### Detection
- **Unusual ID formats** that match no detector and have no label nearby are missed. Damage is limited by the
  type-expected level (a deed stays RESTRICTED), by the pre-send scan on every prompt, and by tokens-only text going out.
- **Street addresses in free text** are caught after cue words ("residing at", "r/o", "address") or as part of a deed party.
  A bare address with no cue keeps its house number and street; only the place names are tokenized.
- **A place name that fills a whole field** (a city or district column) stays readable on purpose; it is not personal data on its own.
- **Layouts where OCR splits a label from its value** can hide a name from every detector. The expected-PII check then
  withholds the redacted file and the LLM call (2 of the 23 realistic samples), so the cost is a missing file, not a leak.
- **Noisy OCR** can over-redact ordinary words as names. That errs on the safe side, but the redacted file can fail
  closed when a junk value cannot be located on the page.

### Reading
- **OCR is English only** (`eng`). Regional scripts are described in DESIGN.md, not shipped. Devanagari pages come out as
  Latin junk and are redacted as names.
- **Deskew covers ±3°**; photos with EXIF rotation and pages scanned sideways are not turned upright; they end as UNKNOWN.
- **DOCX**: body paragraphs and tables only. Headers, footers and embedded images are not read.
- **Embedded images in digital PDFs** (signatures, photos, QR codes) are blanked, not analysed.

### Extraction
- **Real layouts that differ from the samples**: on 15 real public files, 8 got the expected type and every miss failed closed
  to UNKNOWN. On 23 realistic synthetic samples, 223 of 260 fields were exactly right; on 17 scans and photos of them, 138 of 201 (see [`../EVALUATION.md`](../EVALUATION.md)).
- **Label matching is exact, whole-word**. A misspelt label in a noisy scan is missed; a fuzzy matcher is future work.
- **Regional-language labels** (for example MSEDCL's Marathi in a legacy font) are not read; only English labels count.

### Operations
- **Keys and ciphertexts share one Postgres database**, so erasure across backups needs a KMS or a separate key store.
- **Static API keys** stand in for OIDC.
- **No schema migrations tool**: `schema.sql` is idempotent (`IF NOT EXISTS`); Alembic is the next step.
- **Metrics are JSON at `/metrics`**, not Prometheus text format.
- **No local LLM container** in compose. `LLM_BASE_URL` can point at Ollama, but RESTRICTED documents still make no call.
