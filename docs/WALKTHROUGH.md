# Walkthrough: the brief's six topics

## 1. A sale deed's journey, and where its personal data is

| Step | Where the personal data is | Code |
|---|---|---|
| Upload | In request memory, then encrypted on disk. The filename is dropped | `services/document_service.py` |
| Queue | Nowhere: the message holds only the document id | `storage/postgres/queue.py` |
| Read, classify, extract | Worker memory only | `processing/pipeline.py` |
| Hide | Real values go to the encrypted vault; fields and text now hold tokens like `<PERSON_1>`. Aadhaar and PAN are masked and not stored | `privacy/redactor.py`, `privacy/redaction.yaml` |
| Sensitivity | A deed is always `RESTRICTED`, even if no PAN or Aadhaar was found | `privacy/sensitivity.yaml` |
| LLM | No call | `llm/guards/policy.py` |
| Redacted file | Text deleted, not covered; the output is read again before it is kept | `privacy/document_redaction.py` |
| Read back | Tokens by default. `?rehydrate=true` needs the `rehydrator` role and is audited | `api/routes/documents.py` |
| Retention | File, vault key and record are deleted after `RETENTION_DAYS` | `DocumentService.delete_expired` |

## 2. The detector misses an unusual ID

The value stays in the text. These layers limit the damage:
1. The level also comes from the type, so a bill or deed does not become `PUBLIC`.
2. `RESTRICTED` documents never leave.
3. If data the type must contain was not found, nothing is sent or released.
4. Otherwise only token text goes out. The unknown ID itself would still be in it, and the prompt scan uses the same
   detectors, so it would miss it too. This is the remaining risk.

**Fix:** add one recognizer (a pattern and its context words), add a test, and run the evaluation again.

## 3. Tokens or a self-hosted model for a new type?

- **Tokens and an external LLM** when the answer does not need the personal data, for example a summary.
- **A self-hosted model** when the personal data is the answer, or the level is `RESTRICTED`.
- **Neither** when rules are accurate enough. That is our default: free and repeatable.

In code this is one line per level in `policy.py`, and the `LLM_BASE_URL` setting.

## 4. A person asks for all their data to be deleted

- **Find:** tokens are separate per document, so today this means an authorised search through the vault. At scale, store a
  keyed hash of each name, PAN and phone next to its token and look it up. Not built.
- **Delete:** the vault key (the encrypted values become unreadable), both files and the record. Audit the request id, never
  the person's details.
- **Backups:** complete erasure needs the keys in a separate key service with short backup retention.
- **LLM vendor:** it received only tokens or public text, and our log keeps only a hash.

## 5. A state board changes its bill layout overnight

- Values are found by their own shape, so most survive a move. Labels only decide which field a value belongs to.
- A renamed label is one line in `electricity_bill/rules.yaml`.
- Until then, missing fields come back as `null` with a warning, and the total check flags wrong amounts.
- Missing fields rising for one board is the signal to watch. That metric is not built yet.

## 6. Watching accuracy without people reading documents

- **Checks as a signal:** totals that do not add up, amounts that differ from their words. Count them per type and board.
- **Empty fields and confidence:** a layout change shows as a jump.
- **Unknown types and blocked LLM calls:** already counted at `/metrics`.
- **Synthetic documents through production every day:** their right answers are known. The evaluation scripts already do this
  offline.
- **When a person must look:** show the redacted view only, and audit it.
