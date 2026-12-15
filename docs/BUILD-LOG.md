# Build log

How the service was built, 13–15 December 2026, in 11 steps. Each step is one commit on `main`, in this order. Every
step after the first one worked end to end: upload a file, get a result.

For each step: **what** was added, **why**, and **what we learned**. The reasons behind single choices are in
[`DECISIONS.md`](DECISIONS.md).

## 1. Service skeleton and spreadsheets
- **What:** upload and status API, background worker, encrypted vault. CSV, XLSX and JSON files get their personal data
  replaced with tokens such as `<PERSON_1>`; only an authorised role can turn them back.
- **Why first:** structured files need no OCR, so the full privacy path (detect → token → vault → rehydrate) could be
  proven on the simplest input.
- **Learned:** look at the values first and use column headers only as a hint. A header can be missing or wrong.

## 2. Electricity bills, digital and scanned
- **What:** bill fields from digital PDFs, with each state board described in YAML. Tesseract OCR with tilt correction for
  scans. Redaction of the document itself, not only of the JSON.
- **Why:** a black box drawn over a PDF leaves the text selectable. Here the text is deleted, scans are flattened to
  pixels, and the output is read again to check it.
- **Learned:** find a value by its own shape, then use labels to decide which field it is. Layouts move; shapes do not.

## 3. Deeds, notices and the LLM gateway
- **What:** local document typing, sale deeds and public notices, Word files, sensitivity levels, and one gateway that is
  the only path to any LLM.
- **Why:** the sensitivity level decides what may leave the system, so it must be known before any LLM is called. That is
  why an LLM cannot do the typing.
- **Learned:** the gateway must fail closed. If the scanner itself breaks, the call is blocked.

## 4. Postgres, job queue and configuration
- **What:** Postgres for documents, vault, jobs and the LLM call log; a job queue with `FOR UPDATE SKIP LOCKED`;
  retention; metrics; `docker compose up`. LLM vendor and redaction rules became configuration.
- **Why:** results must survive a restart, and two workers must never take the same job. Postgres does both without
  adding a separate queue system.
- **Learned:** real government PDFs broke four detectors that passed on our own samples (dates read as phone numbers,
  ordinary words read as PANs). Detectors now also check a value's shape.

## 5. Choosing the name model
- **What:** a comparison of name-detection models on Indian names, API keys on every document route, and a worker that
  survives errors.
- **Why:** names are the hardest personal data to find. The choice needed numbers ([`EVALUATION.md` §3](EVALUATION.md)).
- **Learned:** extracted fields are cut from raw text, so they need their own redaction pass at the exit.

## 6. Rules in one place, staged classification
- **What:** one validated loader for all YAML rules, document types as enums, and classification as a pipeline of scored
  signals.
- **Why:** a typo in a rule file should stop the service at startup, not fail quietly on a customer's document.
- **Learned:** a document that scores close on two types is safer as `UNKNOWN` than as a guess.

## 7. Production hardening
- **What:** input validation, transactions, safe retry, upload limits, security headers, a one-page UI, Swagger sign-in,
  and exact scoring in the evaluation.
- **Why:** to handle bad input, crashes and two servers acting at once.
- **Learned:** the old scoring was too loose and hid a real bug: every deed address was empty. Exact scoring found it.

## 8. Realistic samples, fail-closed check, design docs
- **What:** 12 samples copying real public layouts, the fixes they led to, the design documents and diagrams.
- **Why:** our own generated files only tested layouts we already knew.
- **Learned:** the first run scored 59%, against 96% on our own files; fixes took it to 87%. One tilted photo kept the
  consumer's name visible, so a document whose expected personal data is *not* found now releases nothing readable.

## 9. Readable UI, more Indian IDs, honest evaluation
- **What:** a clearer UI, full text only on request, more ID types (passport, voter ID, vehicle, GSTIN, card), 11 more
  samples, and an evaluation that says what each number does and does not prove.
- **Why:** the added samples were written after the rules, so they show untuned results.
- **Learned:** they exposed three leaks on the first run (bank account, UAN, a number glued to letters). `UNKNOWN`
  documents now release no text at all.

## 10. LLM call tracing and versioned prompts
- **What:** the `llm/` package split by job; a trace for every call (policy → prompt → scan → call → check) with timings
  and tokens, never text; prompts as versioned YAML; the result's fields declared in the API contract.
- **Why:** to prove what was sent, in what form and with which prompt.
- **Learned:** the pre-send scan blocked all 4 sample documents that needed a redacted call, mostly on false alarms such as
  a bare "Shri" or a date. It now blocks 2, and both still hold real leftover text.

## 11. Strict leak check and scanned samples
- **What:** 17 scans and photos of the samples (tilted, dusty, blurry, sideways) and a leak check that counts any surviving
  word of a name and also reads the redacted file.
- **Why:** clean PDFs are the easy case, and the earlier check only looked for whole values.
- **Learned:** it found leaks the old check had scored as hidden: a name wrapped over two lines, and one name that OCR read
  in two spellings. Both are fixed. One address in a photo is still open ([`EVALUATION.md` §6](EVALUATION.md)).
- **Queue:** the hand-written jobs table from step 4 became the pgmq extension: the same guarantees with less than half the code.
- **Final review:** a full read of the code found bugs the tests had missed. A long Word file lost its text, a trailing comma in
  a CSV shifted its columns, several workers starting on an empty database crashed, and a retry that could not be queued was
  stuck. Each is fixed, with a regression test in `tests/test_review_fixes.py` or `tests/test_postgres.py`.
