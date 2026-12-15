# Evaluation Report

Every number below comes from a command in this repo, run on 14–15 Dec 2026 on one Apple Silicon laptop (CPU only). No real
personal data was used; every Aadhaar in the data fails the Verhoeff checksum, except UIDAI's published sandbox test
number (`9999 4105 7058`) used by positive unit tests.

### What was measured, and how far it can be trusted

| Set | Size | Who wrote it | Tuned on it? | Command | What it shows |
|---|---|---|---|---|---|
| Classifier cases | 15 texts | us | yes | `python -m eval.classifier_eval` | the rules work on the cases we thought of; **not** accuracy on unseen documents |
| Generator set (`synthetic/`) | 12 files | us (code generators) | yes | `python -m eval.run_eval` | end-to-end works on known layouts; field scores are optimistic |
| Realistic set, first 12 (`samples/`) | 12 files | a separate agent, copying real public layouts | partly: their first-run misses drove fixes (59% → 87%) | `python -m eval.local_real_eval samples` | the best guide to unseen layouts we have, but no longer unseen |
| Realistic set, added 11 (`samples/`, `synthetic/more_samples.py`) | 11 files | us, after the rules were done | **no** (only privacy fixes, see §6) | same | untuned field accuracy, PII hidden per file |
| Scans and photos (`samples-scanned/`) | 17 files | us, by re-capturing `samples/` | only leak fixes | `python -m eval.local_real_eval samples-scanned` | how much OCR, tilt and blur cost |
| Names (NER) | 48 names + 19 trap texts | us | model chosen on it | `python -m eval.ner_bakeoff` | name recall; precision only against the trap texts |
| Real public files | 15 files | the web | no | local only (`data/real-samples/`, never committed) | typing + fail-closed behaviour only (no labelled fields) |

**Not measured:** accuracy on real customer documents, regional-language scans, very long deeds (the eval clips at 5
pages), throughput under concurrent load, and LLM output quality with a real provider (all runs use the offline mock).

---

## 1. Document Classification (`eval/classifier_eval.py`)

| Category | Cases | Correct | Accuracy | Notes |
|---|---|---|---|---|
| `EB_BILL` | 6 | 6 | 100% | BESCOM (digital + scan), MSEDCL, TANGEDCO (digital + noisy scan), TSSPDCL (grid) |
| `SALE_DEED` | 2 | 2 | 100% | TN deed, KA deed without `"SALE DEED"` heading |
| `PUBLIC_NOTICE` | 3 | 3 | 100% | Gazette notification, Gazette Part IV name change, circular with no title keyword |
| `UNKNOWN` (fail-closed) | 4 | 4 | 100% | Rental agreement, gift deed, resume, restaurant menu (`needs_fallback=True`) |
| **Total** | **15** | **15** | **100%** | Local rules only, 0 external LLM calls |

These 15 cases were written by us while building the rules, so 100% means "no known case fails", not "100% accurate".
The realistic set in §6 is the fairer test: 1 of its 22 files is typed wrong (a tender notice read as `UNKNOWN`).

---

## 2. Field-Level Extraction Accuracy (`eval/run_eval.py`)

**How it is scored.** Every field is compared **exactly** with the value printed on the page: dates as dates (`05-08-2025` = `2025-08-05`),
amounts as numbers (`1,25,500` = `125500`), text word for word (case and spacing ignored). A field the page does not print must come
back `None`. Nested output is compared leaf by leaf (`sellers[1].address`). A miss that differs only in punctuation is listed
separately (`punctuation_only` in `eval/results/summary.json`) but **still counted as a miss**.

**Caveat.** The ground truth is the same synthetic generators (`synthetic/`) the rules were tuned on, so these numbers show the
rules work end to end on known layouts; they are not a measure of accuracy on unseen real bills or deeds.

| Document | Type | Sensitivity | Exact fields | Misses | Time (s) | Notes |
|---|---|---|---|---|---|---|
| BESCOM (digital) | `EB_BILL` | `CONFIDENTIAL` | **14 / 14** | — | 0.75 |  |
| TANGEDCO (digital) | `EB_BILL` | `CONFIDENTIAL` | **14 / 14** | — | 0.7 |  |
| MSEDCL (digital) | `EB_BILL` | `CONFIDENTIAL` | **14 / 14** | — | 0.76 |  |
| TSSPDCL (grid) | `EB_BILL` | `CONFIDENTIAL` | **14 / 14** | — | 1.11 |  |
| TANGEDCO (noisy scan) | `EB_BILL` | `CONFIDENTIAL` | **11 / 14** | `bill_date`, `tariff_category`, `taxes` | 1.8 | 1.5° skew, 150 specks at 150 dpi: OCR garbles 3 values |
| TSSPDCL (photo PNG) | `EB_BILL` | `CONFIDENTIAL` | **14 / 14** | — | 2.94 |  |
| TN Sale Deed (digital) | `SALE_DEED` | `RESTRICTED` | **19 / 20** | `property_description.extent` | 1.26 | extent `2400 Sq. Ft` vs `Sq. Ft.`: trailing dot trimmed |
| KA Sale Deed (digital) | `SALE_DEED` | `RESTRICTED` | **23 / 23** | — | 1.44 | 2 sellers sharing one address |
| KA Sale Deed (DOCX) | `SALE_DEED` | `RESTRICTED` | **23 / 23** | — | 1.37 |  |
| TN Sale Deed (scanned) | `SALE_DEED` | `RESTRICTED` | **17 / 20** | `sellers[0].address`, `buyers[0].address`, `property_description.extent` | 4.17 | OCR drops the `-` before the pincode in 2 addresses; extent dot |
| Gazette Notification | `PUBLIC_NOTICE` | `PUBLIC` | **5 / 5** | — | 0.31 |  |
| Title Notice | `PUBLIC_NOTICE` | `CONFIDENTIAL` | **5 / 5** | — | 0.23 | prints no authority or reference: expected `None`, got `None` |
| **Total** | | | **173 / 180 (96.1%)** | 4 of 7 misses are punctuation only | | |

*Structured `CSV`/`XLSX`/`JSON`:* parsed, not guessed (`tables` confidence `1.0`); masking is covered by `tests/test_pii.py`.

---

## 3. PII Detection & NER Bake-Off (`eval/ner_cases.json`, `eval/ner_bakeoff.py`)

### Production PII Pipeline (`en_core_web_trf` + Context Rules + Pattern Validators)
- **`PERSON` detection** (48 Indian names across deeds, bills, notices, gazette officers + 19 negative trap texts):
  - **Recall:** `46 / 48` (**95.83%**)
  - **Precision against the 19 trap texts only:** `46 / 47` (**97.87%**, 1 trap false positive in the full pipeline; the
    bake-off below counted 2 for the model + context rules alone, before the shape filters). This is not full precision:
    §6 shows the same detector over-tags city and branch names in spreadsheets.
- **ID, Context & False-Positive Suite:** **`7 / 7` (100%)**
  - Valid Verhoeff Aadhaar (`9999 4105 7058`) detected; bare invalid-checksum Aadhaar rejected; labelled invalid-checksum Aadhaar (`Aadhaar No. 4991 1866 5247`) caught by context rule (`IN_AADHAAR`, masked, never vaulted).
  - `IN_PAN`, `ADDRESS` (`residing at ...`), `SURVEY_NUMBER` (`Survey No. ...`) caught; government-act dates (`02.01.2019`), serial numbers (`S. No. 114`), and `"generating company"` produce zero false alarms.

### Model Selection Bake-Off Summary (`eval/results/ner_bakeoff.json`)
| Model (+ Context Rules) | Recall (48 names) | Trap False Alarms (19 traps) | False Names / Real Govt Page | CPU Latency / Page |
|---|---|---|---|---|
| `spaCy en_core_web_lg` | 91.7% (44/48) | 9 | 1.0 | 25 ms |
| **`spaCy en_core_web_trf` (selected)** | **95.8% (46/48)** | **2** | **0.0** | **154 ms** |
| `GLiNER knowledgator/gliner-pii-base-v1.0 @0.5` | 97.9% (47/48) | 3 | 0.3 | 238 ms |
| `GLiNER urchade/gliner_multi_pii-v1 @0.7` | 97.9% (47/48) | 3 | 1.3 | 504 ms |
| `GLiNER nvidia/gliner-pii @0.5` | 95.8% (46/48) | 6 | 0.6 | 850 ms |

---

## 4. Privacy & End-to-End Redaction Proofs
- **No-PII-to-LLM Spy Test (`tests/test_no_pii_reaches_the_llm.py`):** Uploads synthetic BESCOM bill, TN/KA sale deeds, Gazette notification, and Title verification notice end-to-end through FastAPI + worker + `LlmGateway` spy. Asserts **0 raw PII strings** appear in any outgoing system/user prompt (including retries) or in any stored JSON result.
- **PDF Redaction Verification (`tests/test_document_redaction.py`):** Confirms deleted text objects on digital PDFs, scrubbed embedded images/QR blocks, removed metadata/links/annotations, and zero recoverable PII when re-OCR'ing flattened scan PDFs.
- **AST Import Boundary Test (`tests/test_architecture.py`):** Verifies no file outside `app/processing/llm/` imports LLM SDKs or HTTP client modules, and `app/domain/` imports stdlib only.

---

## 5. Measured 5-Page Scanned Document Latency (`eval/run_eval.py`)

Measured on a 5-page 150 DPI skewed scanned PDF (Apple Silicon CPU, Tesseract `eng`, `en_core_web_trf`):

| Stage | Time (s) | Share | Bottleneck |
|---|---|---|---|
| `reader.read` (projection-profile deskew + Tesseract OCR) | 2.53 s | 42% | Tesseract CPU |
| classify + extract + `en_core_web_trf` NER + sensitivity | 1.27 s | 21% | Transformer NER |
| `document_redaction.redact` (pixel blanking + `scrub()` + re-OCR verify) | 2.17 s | 36% | Re-OCR verification |
| **Total 5-page scanned PDF** | **5.96 s** | **100%** | **~1.2 s / page** |
| **Baseline: 3-page digital Sale Deed PDF** | **1.27 s** | — | Text layer |

One run, one document, one process (numbers move by about ±10% between runs). Not a load test.

- **Image-level redaction, before and after (`docs/images/`):** a synthetic BESCOM bill scanned at 150 dpi, tilted 1.5° with
  specks. The page is straightened, the account number, name and address are blacked out (with their tokens), and the PIN
  code stays readable by design.

  | Before | After |
  |---|---|
  | ![scanned bill before redaction](docs/images/scan-before.png) | ![scanned bill after redaction](docs/images/scan-after.png) |

- **A missed detector fails closed (`tests/test_pii.py::test_a_bill_whose_name_was_missed_never_reaches_the_llm`):** an
  EB bill always carries a name, an address and a consumer number. If no detector finds one of them, the detectors most
  likely missed it, so the document gets **no LLM call, no redacted file and no full text**, and a warning names what is missing. This
  check was added after the spot-bill photo below showed that OCR splitting a label from its value let the name through.

---

## 6. Realistic samples modelled on real documents (`samples/`, `eval/local_real_eval.py samples`)

23 synthetic documents whose layout and wording copy real public documents. Every value is invented; every Aadhaar fails
Verhoeff. Expected values (`samples/expected.json`) were written from what each page prints, never from what the system
returned. Fields are scored exactly as in §2. **PII hidden** counts the raw personal values printed on the page (names,
addresses, IDs, phones, accounts) that appear nowhere in the redacted result or the redacted file. One surviving word of a
name, or one part of an address, counts as a leak (details under "Scans and photos" below).

**Totals (23 files): fields 223 / 260 (86%) · PII values hidden 117 / 117 · classified correctly 22 / 23.**

Of the 117, the 4 on `payslip_table_negative.pdf` are hidden because an `UNKNOWN` document releases no text and no
redacted file, **not** because they were detected: the name model still misses a name sitting between two table
columns (see below). Every other value was detected and replaced.

### The first 12 (built after the rules; their misses then drove fixes)
First run 106 / 179 (59%); after the fixes (dotted "S/o.", the deed's own document number, label variants such as
"Net Amt Due", spot-bill labels, ISO dates) **156 / 179 (87%)**. Because the fixes were made against them, read this as
a tuned score.

| Sample | Type | Sensitivity | Exact fields | PII hidden | Misses |
|---|---|---|---|---|---|
| `aeml_grid_style.pdf` | `EB_BILL` | `CONFIDENTIAL` | **12/18** | 3/3 | `consumer_name`, `service_address`, `billing_period_start`, `billing_period_end`, `previous_reading`, `current_reading` |
| `bescom_print_style.pdf` | `EB_BILL` | `CONFIDENTIAL` | **17/18** | 3/3 | `service_address` |
| `gazette_part2_notification.pdf` | `PUBLIC_NOTICE` | `PUBLIC` | **6/6** | 0/0 | — |
| `gazette_part4_change_of_name.pdf` | `PUBLIC_NOTICE` | `CONFIDENTIAL` | **5/6** | 4/4 | `date` |
| `ka_kraya_patra_realistic.pdf` | `SALE_DEED` | `RESTRICTED` | **25/25** | 8/8 | — |
| `msedcl_specimen_style.pdf` | `EB_BILL` | `CONFIDENTIAL` | **16/18** | 3/3 | `service_address`, `tariff_category` |
| `newspaper_title_notice.pdf` | `PUBLIC_NOTICE` | `CONFIDENTIAL` | **6/6** | 3/3 | — |
| `rental_agreement_negative.pdf` | `UNKNOWN` | `RESTRICTED` | **2/2** | 6/6 | — |
| `tn_sale_deed_realistic.pdf` | `SALE_DEED` | `RESTRICTED` | **22/22** | 6/6 | — |
| `tnpdcl_bimonthly_style.pdf` | `EB_BILL` | `CONFIDENTIAL` | **16/18** | 3/3 | `service_address`, `bill_date` |
| `ts_sale_deed_realistic.pdf` | `SALE_DEED` | `RESTRICTED` | **22/22** | 6/6 | — |
| `tsspdcl_spot_bill_photo.png` | `EB_BILL` | `CONFIDENTIAL` | **7/18** | 3/3 | `consumer_number`, `consumer_name`, `service_address`, `billing_period_start`, `billing_period_end`, `bill_date`, `due_date`, `current_reading`, `fixed_charges`, `energy_charges`, `total_amount` |

### The added 11 (written after the rules; field rules not changed for them)
Two deeds (a scanned Andhra deed with two buyers, a Maharashtra deed as DOCX), two notices (a lost-deed newspaper notice,
a municipal e-tender notice with no personal data), four structured files (XLSX KYC sheet, nested loan JSON, payroll
CSV, a branch list with no personal data) and three out-of-scope negatives (property-tax receipt, salary slip, and a
fake payslip in a two-column HR layout added after a real payslip showed the name leak below).
Generated by `python -m synthetic.more_samples`. **Fields 67 / 81 (83%), untuned.**

| Sample | Type | Sensitivity | Exact fields | PII hidden | Misses |
|---|---|---|---|---|---|
| `ap_sale_deed_scanned.pdf` | `SALE_DEED` | `RESTRICTED` | **23/29** | 14/14 | `sub_registrar_office`, `sellers[0].address`, `buyers[0].address`, `buyers[1].name`, `buyers[1].address`, `property_description.extent` |
| `branch_directory.csv` | `STRUCTURED_DATA` | `INTERNAL` | **2/2** | 0/0 | — |
| `employee_payroll.csv` | `STRUCTURED_DATA` | `CONFIDENTIAL` | **2/2** | 6/6 | — |
| `kyc_customers.xlsx` | `STRUCTURED_DATA` | `RESTRICTED` | **2/2** | 15/15 | — |
| `loan_accounts.json` | `STRUCTURED_DATA` | `CONFIDENTIAL` | **2/2** | 8/8 | — |
| `lost_deed_newspaper_notice.pdf` | `PUBLIC_NOTICE` | `CONFIDENTIAL` | **6/6** | 4/4 | — |
| `mh_sale_deed.docx` | `SALE_DEED` | `RESTRICTED` | **24/26** | 12/12 | `sub_registrar_office`, `property_description.extent` |
| `municipal_tender_notice.pdf` | `UNKNOWN` | `RESTRICTED` | **0/6** | 0/0 | `document_type`, `sensitivity_level`, `title`, `issuing_authority`, `date`, `reference_number` |
| `payslip_table_negative.pdf` | `UNKNOWN` | `RESTRICTED` | **2/2** | 4/4 | — |
| `property_tax_receipt_negative.pdf` | `UNKNOWN` | `RESTRICTED` | **2/2** | 2/2 | — |
| `salary_slip_negative.pdf` | `UNKNOWN` | `RESTRICTED` | **2/2** | 4/4 | — |

**What this set found, and what was fixed (each fix has a regression test in `tests/test_pii.py`):**
- **3 leaks on its first run (102 / 105 values hidden), all in the full text:** the salary slip's bank account and UAN
  (no rule knew "A/c No" / "UAN" outside bills → a labelled account rule, and `ACCOUNT_NUMBER` added to the entity list
  so the pre-send scan checks it too); the MSEDCL consumer number repeated glued to letters ("MSEDCL1700…") in a payment
  line (→ known long numbers are replaced even when glued to letters). Then the JSON file, once the eval stopped skipping
  it, leaked one borrower's name and both loan numbers: a list of records nested in an object was read as one text cell
  (→ each such list is now its own table, `borrower.name` a real column). After the fixes: 113 / 113.
- **A name in a two-column table row is not detected (found with a real payslip, reproduced by
  `payslip_table_negative.pdf`).** spaCy's name model reads `EMPNAME  <name>  STD DAYS 30.00` as one run and tags no
  person; the same name alone or in a sentence is found. Contained, not fixed: an `UNKNOWN` document now releases no
  full text and no redacted file, only type, level and counts. Splitting rows into cells finds the name (as one span)
  but also tags labels such as "UAN NO" as people; `urchade/gliner_multi_pii-v1` found it cleanly on that page but had
  more false alarms in the bake-off (§3). A proper fix needs a wider comparison first.
- **Not fixed, reported:**
  - *Over-redaction in spreadsheets:* the branch list has no people but 5 `PERSON` hits (branch and city names); the KYC
    sheet has 6 for 3 people (its city column); the loan JSON 3 for 2 (the branch). Safe (it hides more, never less) but
    it hides useful data. This is the name model guessing on short capitalised cells.
  - *The tender notice is typed `UNKNOWN`:* it fails closed (`RESTRICTED`, no LLM), so it is safe, but nothing is
    extracted. Not tuned, so the score stays honest.
  - *Scanned deed:* OCR loses the sub-registrar office, addresses and the second buyer's name (6 of 29 fields).

### Scans and photos (`samples-scanned/`)
The documents above, printed and captured again: 10 scanned PDFs, 5 phone-style JPEGs, 1 blurry photo and 1 scan fed in
sideways (tilt up to 2.5°, dust, 90–200 dpi). Generated, not from a real scanner or phone. Built by
`uv run python -m synthetic.scan_samples`; scored by `uv run python -m eval.local_real_eval samples-scanned`.

| Set | Files | Fields | Personal values hidden (strict check) |
|---|---|---|---|
| `samples/` | 23 | 223 / 260 | 117 / 117 |
| `samples-scanned/` | 17 | 138 / 201 | **60 / 62** |

**The leak check is strict.** It reads both the JSON result and the redacted file (OCR on scans). One surviving word of a
name, an ID in any spacing, or one part of an address counts as a leak. The earlier check only looked for whole values and
missed two partial leaks in `samples/`. It cannot see a value that OCR itself misreads in the redacted file.

**Found and fixed:** a name wrapped over two lines lost its second half; a name printed as "H R" instead of "H.R." stayed
visible; OCR read one seller's name in two spellings and only one was hidden. First run on scans: 58 / 62.

**Still open:**
- `lost_deed_newspaper_notice_photo.jpg`: OCR glued a quote mark into "residing at", so the house number and street stay
  visible. The name, phone and area are hidden.
- `tnpdcl_bimonthly_style_photo.jpg`: the area "MYLAPORE" is visible as the name of the electricity section office. The
  consumer's own address is hidden, so this is the check being strict.
- Fields drop on scans (69% against 86%), mostly deed boundaries and addresses, and nearly everything on the blurry photo.
- The sideways scan is not turned upright: it is typed `UNKNOWN`, so nothing readable is released.

### Fail closed
**Redacted files withheld:** every `UNKNOWN` document (we cannot check its detectors against anything), plus
`aeml_grid_style.pdf` and `tsspdcl_spot_bill_photo.png`. No detector found the consumer's
name or address on these two layouts, so no redacted copy, no full text and no LLM call (field scores unchanged).
Before this check, the photo's redacted copy still showed the name: the reason the check exists.

Remaining misses: the spot-bill photo is limited by OCR (tilted thermal print: "1819.50" read for "819.50", "USC No" split
over two lines); multi-line addresses in two-column bill layouts; a few judgement calls (Gazette Part IV week-range date).

**Real public files** (15, local only, never committed: `data/real-samples/`): 8 typed as expected; every miss fails
closed (UNKNOWN → RESTRICTED → no LLM): 640×480 BESCOM photos too small to OCR, a KSEB bill (board not configured), a
payment receipt and an Act (neither is one of the three types).
