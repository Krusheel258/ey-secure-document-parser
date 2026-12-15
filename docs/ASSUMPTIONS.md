# Assumptions and known limitations

## How we read the brief

| Question | Our reading |
|---|---|
| Do the brief's words map to the four levels? | "Public" → `PUBLIC`, "confidential" → `CONFIDENTIAL`, "highly confidential" (deeds) → `RESTRICTED` |
| What does the level describe? | The **original** document. Hiding values does not lower it, so a deed never goes to an external LLM |
| How is the level decided? | The stricter of the personal data found and the data expected for that type |
| Officials named in public documents | A name is personal data, so the document becomes `INTERNAL` and names are tokenized before the LLM |
| Types outside the list (rental deed, tax receipt) | `UNKNOWN` → `RESTRICTED`: only the type, level and counts are released, with no text and no redacted file |
| Which fields are hidden? | Every field the brief marks confidential, and personal data found inside any other field. Amounts and meter readings stay visible |
| PIN code and IFSC | Visible: on its own, neither points to a person |
| Aadhaar | All 12 digits masked, never stored, masked even for the `rehydrator` role |
| Aadhaar test data | Our numbers fail the checksum, as the brief asks. A 12-digit number next to "Aadhaar" is still treated as Aadhaar. The positive test uses UIDAI's published number `9999 4105 7058` |
| Confidence | A simple score: 0.95 from PDF text, 0.80 from OCR, 0.70 from the LLM, at most 0.50 if a check fails. Not a probability |
| Missing values | `null`, with a warning |
| Retention | One `RETENTION_DAYS` for originals, redacted files, vault and results |
| Dates and totals | Day first on input, ISO 8601 on output. Bill totals may differ by ₹1 for rounding |

## Known limitations

**Finding personal data**
- An unusual ID with no known shape and no label nearby is missed. The type's expected level, the prompt scan and the
  expected-data check limit the damage.
- A street address with no cue word ("residing at", "address") keeps its house number and street.
- Noisy OCR and spreadsheets can hide ordinary words as names. This is safe, but some useful data is lost.

**Reading**
- OCR is English only. Regional-language labels and pages are not read.
- Tilt is corrected up to 3°. Sideways pages end as `UNKNOWN`.
- In DOCX files only paragraphs and tables are read, not headers, footers or images.
- Images inside digital PDFs (signatures, QR codes) are blanked, not analysed.

**Extraction**
- Labels must match exactly, so a label misread by OCR is missed. Scores and open failures are in
  [`EVALUATION.md`](EVALUATION.md).

**LLM**
- A text over 40,000 characters (about 15 pages) is not sent: half a document would give a wrong summary. A warning says so.

**Operations**
- Vault keys and encrypted values share one database, so they share backups.
- A document that takes longer than 10 minutes would be picked up by a second worker. The 100-page limit keeps documents
  below that.
- Not built: company login (OIDC), migrations tool, Prometheus metrics, a local LLM container. A local LLM can be set with
  `LLM_BASE_URL`, but `RESTRICTED` documents still make no call.
