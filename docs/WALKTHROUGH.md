# Walkthrough: the brief's discussion topics

Short answers to the six walkthrough topics in the brief, each pointing to the code.

## 1. A sale deed's journey: where each piece of PII lives at each step

| Step | Where the PII is | Code |
|---|---|---|
| Upload | Request memory only. The filename is dropped; the bytes are hashed and encrypted (AES-256-GCM, AAD `file:<id>`) before they touch disk | `services/document_service.py`, `storage/file_store.py` |
| Queue | Nowhere: a job holds only the document id | `storage/postgres/queue.py` |
| Read + classify | Worker memory: page text and word boxes. Rules classify the document as SALE_DEED with no network call | `processing/reading/`, `processing/classification/` |
| Extract | Worker memory: sellers, buyers, witnesses, PAN, Aadhaar, address, survey number, consideration | `extraction/sale_deed/extractor.py` |
| Detect + tokenize | Originals go to the **vault** (encrypted, per-document key), except Aadhaar, which is masked and never stored. Fields and text now hold `<PERSON_1>`-style tokens | `privacy/pii.py`, `privacy/tokens.py` |
| Sensitivity | PAN/Aadhaar expected for deeds → **RESTRICTED**, even if the detectors found none | `privacy/sensitivity.py` |
| LLM | **Nothing leaves.** RESTRICTED gets no external call, so deeds are extracted by local rules | `llm/guards/policy.py` |
| Redacted file | A PDF with the text removed (not covered), scrubbed, and re-read before it is kept | `privacy/document_redaction.py` |
| Store | `documents.result` holds tokens only; the original file stays encrypted; the vault stays encrypted | `storage/postgres/` |
| Read API | Tokens by default; full text only with `?include=text`. `?rehydrate=true` needs the rehydrator role and writes an audit event; Aadhaar stays masked | `api/routes/documents.py` |
| Retention | After `RETENTION_DAYS`: the file, vault key and record are deleted; deleting the key leaves the ciphertext unreadable | `DocumentService.delete_expired` |

## 2. The PII detector misses an unusual ID format

What happens: the value stays in the text as plain text. How the damage is limited, layer by layer:
1. **The level comes from the type as well as the findings.** A deed or a bill keeps its expected level, so a miss does not
   lower it to PUBLIC.
2. **A type's expected PII that no detector found blocks the document.** A bill with no detected name or address gets
   no LLM call, no redacted file and no full text, plus a warning (`sensitivity.missing_expected`). Found on a tilted spot-bill photo,
   where OCR split "Name" from its value.
3. **RESTRICTED never leaves.** For deeds and unknown types, a miss stays inside the trusted zone.
4. **The pre-send scan** runs the detectors again on the final prompt and blocks the call on a hit.
5. **Only token text goes out** for INTERNAL and CONFIDENTIAL documents. An unknown ID would go out only if nothing near it
   was detected.
6. **The fix:** add one recognizer (a regex plus context words in `privacy/rules.yaml`), add a test case, and re-run the
   eval. To find misses without reading documents, watch the fields that come back empty (see topic 6).

## 3. Pseudonymization or a self-hosted model for a new document type?

- **Pseudonymize** (tokens → external LLM) when the task survives tokens: summaries, classification of a clause, filling in
  structure. The PII is not the answer, and the expected level is INTERNAL or CONFIDENTIAL.
- **Self-hosted model** when the PII **is** the answer (extracting names, IDs, addresses), when the level is RESTRICTED, or
  when the text is so dense with PII that tokens leave nothing to reason about.
- **Neither** when rules reach the target accuracy, which is the default for us: they cost $0 and are deterministic.
- In code, this is one policy line per level (`llm/guards/policy.py`) and one provider setting (`LLM_BASE_URL` pointed at Ollama or vLLM).

## 4. A data subject asks for all their data to be deleted (DPDP right to erasure)

- **Find their documents:** tokens are scoped per document, so a person is found by an authorised search over the vault
  (decrypt and match) or, at scale, by a keyed hash index (HMAC of normalised name, PAN or phone) stored beside each token.
  That index is the planned addition.
- **Erase:** delete the vault key (crypto-shredding makes the ciphertext unreadable), the encrypted original and redacted
  files, and the record. Write an audit event with the request id, never the person's details.
- **Backups:** keys and data are in separate tables. True erasure across backups needs keys in a KMS or a separate store
  with short backup retention, as noted in DESIGN.md.
- **LLM vendors:** only token text or PII-free public text was sent, and the call log keeps only a hash, so there is nothing
  personal to erase there.

## 5. A state board changes its bill layout overnight

- **Values are found by their own shape**, so most fields survive a move. Labels only decide which field a value belongs to.
- **A renamed label** is one line added to that board's list in `electricity_bill/rules.yaml`. No code changes, no
  deploy of Python code, and the rules loader checks the file at startup.
- **Meanwhile, nothing leaks:** missing fields come back `null` with a warning and a lower confidence; the total check
  fails loudly instead of returning wrong numbers; a CONFIDENTIAL bill can use the LLM gap-fill on token text.
- **Detection:** a rise in null fields or failed checks for one board on the metrics shows the change within hours.

## 6. Monitoring extraction accuracy without humans viewing documents

- **Validation as a proxy:** bill totals that do not add up, deed figures that do not match their words, dates in the
  future. Count failures per type and board; these counts carry no PII.
- **Coverage:** the null rate per field per board, and the confidence distribution. A layout change shows up as a step change.
- **Drift:** the share of UNKNOWN, classifier margins, and gateway outcomes (blocked, schema retry) from `llm_calls`.
- **Ground truth without reading:** a synthetic canary set on the same layouts runs through production every day; we
  already have the harness (`eval/run_eval.py`, `eval/local_real_eval.py`).
- **When a human must look:** they see the redacted view only, through a review queue for low-confidence fields, and
  every view is audited.
