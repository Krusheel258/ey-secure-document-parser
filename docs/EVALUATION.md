# Evaluation report

All numbers come from commands in this repo, run on 15 December 2026 on one Apple Silicon laptop (CPU only). All test
data is synthetic. LLM calls use the offline mock, so these scores measure the rules, OCR and name model only.

## 1. Results

| What we measured | Result |
|---|---|
| Field accuracy, clean layouts we tuned on (12 files) | **173 / 180 (96%)** |
| Field accuracy, realistic layouts (23 files) | **223 / 260 (86%)** |
| Field accuracy, scans and photos of those (17 files) | **138 / 201 (69%)** |
| Personal values hidden, realistic files | **117 / 117** |
| Personal values hidden, scans and photos | **60 / 62** (the two misses are in [§5](#5-what-still-fails)) |
| Names found by the PII detector (48 Indian names) | **recall 95.8%, precision 97.9%** (precision against 19 trap texts only) |
| Document type | **15 / 15** on our own cases, **22 / 23** on the realistic files |
| 5-page scan, end to end | **6.5 s** |

**How far to trust this.** The 96% is optimistic: we wrote both the files and the rules. The best guide to a new layout is
the 11 realistic files added after the rules were finished: **67 / 81 (83%)**, with no field rule tuned on them. The other 12
realistic files scored 59% on their first run and 87% after we fixed what they exposed.

**Not measured:** real customer documents, regional languages, many uploads at once, and the quality of a real LLM's replies.

## 2. Field accuracy

A field counts only if it matches the printed value exactly. Dates are compared as dates and amounts as numbers. A field the
page does not print must come back empty.

| Document type | Clean layouts | Realistic layouts |
|---|---|---|
| Electricity bills | 81 / 84 (6 files) | 68 / 90 (5 files) |
| Sale deeds | 82 / 86 (4 files) | 116 / 124 (5 files) |
| Public notices | 10 / 10 (2 files) | 23 / 30 (5 files) |
| CSV, XLSX, JSON (type and level only) | covered by unit tests | 8 / 8 (4 files) |
| Out-of-scope files, must be `UNKNOWN` | covered by classifier cases | 8 / 8 (4 files) |

Two realistic bills account for most of the missing bill fields: a photographed thermal slip (7 / 18) and a grid layout whose
labels sit above the values (12 / 18). The missing notice fields come mostly from one tender notice that was typed `UNKNOWN`.

## 3. PII detection

**Names.** We compared models on 48 Indian names and 19 trap texts (company names, Acts, places):

| Model, with our context rules | Names found | False alarms on traps | False names per real government page | Time per page |
|---|---|---|---|---|
| spaCy `en_core_web_lg` | 44 / 48 | 9 | 1.0 | 25 ms |
| **spaCy `en_core_web_trf` (chosen)** | **46 / 48** | **2** | **0.0** | **154 ms** |
| GLiNER `knowledgator/gliner-pii-base` | 47 / 48 | 3 | 0.3 | 238 ms |
| GLiNER `urchade/gliner_multi_pii` | 47 / 48 | 3 | 1.3 | 504 ms |
| GLiNER `nvidia/gliner-pii` | 46 / 48 | 6 | 0.6 | 850 ms |

In the full pipeline our shape checks remove one of the two false alarms, which gives 46 / 47 = 97.9% precision.

**ID numbers.** All 7 checks pass: valid and invalid Aadhaar checksums, PAN, address and survey number are handled correctly,
and dates and serial numbers are not mistaken for IDs.

## 4. Proof that personal data does not leak

| Claim | How it is checked |
|---|---|
| No personal value reaches the LLM | A spy provider records every prompt for bills, deeds and notices: [`test_no_pii_reaches_the_llm.py`](../tests/test_no_pii_reaches_the_llm.py) |
| The redacted file hides values, not just covers them | Text is deleted, scans are flattened, and the output is read again: [`test_document_redaction.py`](../tests/test_document_redaction.py) |
| Nothing but the gateway can call an LLM | A test scans the imports of every file: [`test_architecture.py`](../tests/test_architecture.py) |
| A missed name blocks the document | A bill with no name found gets no LLM call, no redacted file and no full text: [`test_pii.py`](../tests/test_pii.py) |

The leak check behind "117 / 117" is strict. It reads the JSON result and the redacted file (with OCR on scans), and **one
surviving word** of a name or one part of an address counts as a leak. It cannot see a value that OCR misreads.

Some values are hidden because the document was withheld, not because they were detected. This applies to every `UNKNOWN`
file, and to the bills where no name or address was found.

A scanned bill before and after redaction (synthetic, 150 dpi, tilted 1.5°). The PIN code stays readable on purpose.

| Before | After |
|---|---|
| ![scanned bill before redaction](images/scan-before.png) | ![scanned bill after redaction](images/scan-after.png) |

## 5. What still fails

- **Two partial leaks in photos.** In one lost-deed notice, OCR glued a quote mark to "residing at", so the house number and
  street stay visible. In one bill, "MYLAPORE" is visible as the name of the electricity office; the customer's address is hidden.
- **Names between two table columns** are missed by the name model (found on a payslip). Such a file is `UNKNOWN`, so nothing
  readable is released.
- **Scans lose fields:** mostly addresses and deed boundaries, and nearly everything on a blurry photo. A page scanned sideways
  is not turned upright and ends as `UNKNOWN`.
- **Spreadsheets hide too much:** some city and branch names are treated as people. Safe, but useful data is lost.
- **A tender notice is typed `UNKNOWN`,** so nothing is extracted from it.

## 6. Speed

| Stage, 5-page scan at 150 dpi | Time | Share |
|---|---|---|
| Straighten the pages and OCR | 3.1 s | 48% |
| Classify, extract, find names | 1.2 s | 19% |
| Redact the file, then read it again to check | 2.2 s | 33% |
| **Total** | **6.5 s (1.3 s a page)** | |

A 3-page digital deed takes 1.2 s. This is one run of one document; repeat runs vary by about 10%.

**LLM cost per document.** Spreadsheets, deeds, unknown types and complete bills make no LLM call, so they cost $0. A public
notice, or a bill with missing fields, costs about $0.0001–$0.0004. This is an estimate at `gemini-2.5-flash` and `gpt-4o-mini`
prices, not a measurement.

## 7. A first look at a real LLM

On 16 December 2026 we ran 7 synthetic samples through `gemini-3.5-flash-lite` with the live prompts (v3). This is a quick look, not a score.

| What happened | Samples |
|---|---|
| Valid reply on the first try | 6 of 7 |
| Stopped by our own scan before sending (a false alarm on a place name) | 1 of 7 |
| Notices: issuing authority correct or correctly empty | 4 of 4 |
| Notices: wrong value | 1: a gazette issue number given as the reference number |
| Scanned bills: wrong value | 1: `LATA` for `LA1A`, misread by OCR |

Each call used about 600–1,000 input tokens and 16–140 output tokens. An earlier prompt (v2) named the advocate as the issuing
authority of a private notice; v3 fixed that.

## 8. Run it yourself

```bash
uv run python -m eval.run_eval                          # clean layouts, PII detection, speed
uv run python -m eval.classifier_eval                   # document type
uv run python -m eval.local_real_eval samples           # realistic files
uv run python -m eval.local_real_eval samples-scanned   # scans and photos
uv run python -m eval.ner_bakeoff                       # name model comparison (downloads the models)
```

Each command prints the score, the missed fields and any leaked value for every file.
