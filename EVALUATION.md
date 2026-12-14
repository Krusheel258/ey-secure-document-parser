# Evaluation Report

Measured directly against the synthetic dataset and evaluation harnesses (`eval/run_eval.py`, `eval/classifier_eval.py`, `eval/ner_bakeoff.py`). No real personal data was used; all Aadhaar test inputs use invalid Verhoeff checksums or UIDAI's published sandbox test number (`9999 4105 7058`).

---

## 1. Document Classification (`eval/classifier_eval.py`)

| Category | Cases | Correct | Accuracy | Notes |
|---|---|---|---|---|
| `EB_BILL` | 6 | 6 | 100% | BESCOM (digital + scan), MSEDCL, TANGEDCO (digital + noisy scan), TSSPDCL (grid) |
| `SALE_DEED` | 2 | 2 | 100% | TN deed, KA deed without `"SALE DEED"` heading |
| `PUBLIC_NOTICE` | 3 | 3 | 100% | Gazette notification, Gazette Part IV name change, circular with no title keyword |
| `UNKNOWN` (fail-closed) | 4 | 4 | 100% | Rental agreement, gift deed, resume, restaurant menu (`needs_fallback=True`) |
| **Total** | **15** | **15** | **100%** | Local rules only, 0 external LLM calls |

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
  - **Precision (vs trap texts):** `46 / 47` (**97.87%**, 1 trap false positive in the full pipeline; the bake-off below
    counted 2 for the model + context rules alone, before the shape filters)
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
| `reader.read` (projection-profile deskew + Tesseract OCR) | 2.5 s | 41% | Tesseract CPU |
| classify + extract + `en_core_web_trf` NER + sensitivity | 1.52 s | 25% | Transformer NER |
| `document_redaction.redact` (pixel blanking + `scrub()` + re-OCR verify) | 2.15 s | 35% | Re-OCR verification |
| **Total 5-page scanned PDF** | **6.16 s** | **100%** | **~1.23 s / page** |
| **Baseline: 3-page digital Sale Deed PDF** | **1.24 s** | — | Text layer |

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

12 synthetic documents whose **layout and wording copy real public documents** (MSEDCL bill specimens, Adani "know your
bill" grid, BESCOM / TNPDCL prints, a TSSPDCL thermal spot-bill photo, TN / Karnataka / Telangana sale deeds, Gazette Part II
and Part IV, a newspaper title notice, a rental-agreement negative). Every value is invented; every Aadhaar fails Verhoeff.
Expected outputs in `samples/expected.json`, scored exactly like section 2. They were built after the rules, so unlike the
generator set they were **not** tuned against: the first run scored **106 / 179 (59%)**. The misses drove the fixes
(dotted relations "S/o.", the deed's own document number vs. a quoted one, label variants such as "Net Amt Due", spot-bill
labels, ISO dates for every type). After the fixes: **156 / 179 (87%)**.

| Sample | Type | Sensitivity | Exact | Misses |
|---|---|---|---|---|
| `aeml_grid_style.pdf` | `EB_BILL` | `CONFIDENTIAL` | **12/18** | `consumer_name`, `service_address`, `billing_period_start`, `billing_period_end`, `previous_reading`, `current_reading` |
| `bescom_print_style.pdf` | `EB_BILL` | `CONFIDENTIAL` | **17/18** | `service_address` |
| `gazette_part2_notification.pdf` | `PUBLIC_NOTICE` | `PUBLIC` | **6/6** | — |
| `gazette_part4_change_of_name.pdf` | `PUBLIC_NOTICE` | `CONFIDENTIAL` | **5/6** | `date` |
| `ka_kraya_patra_realistic.pdf` | `SALE_DEED` | `RESTRICTED` | **25/25** | — |
| `msedcl_specimen_style.pdf` | `EB_BILL` | `CONFIDENTIAL` | **16/18** | `service_address`, `tariff_category` |
| `newspaper_title_notice.pdf` | `PUBLIC_NOTICE` | `CONFIDENTIAL` | **6/6** | — |
| `rental_agreement_negative.pdf` | `UNKNOWN` | `RESTRICTED` | **2/2** | — |
| `tn_sale_deed_realistic.pdf` | `SALE_DEED` | `RESTRICTED` | **22/22** | — |
| `tnpdcl_bimonthly_style.pdf` | `EB_BILL` | `CONFIDENTIAL` | **16/18** | `service_address`, `bill_date` |
| `ts_sale_deed_realistic.pdf` | `SALE_DEED` | `RESTRICTED` | **22/22** | — |
| `tsspdcl_spot_bill_photo.png` | `EB_BILL` | `CONFIDENTIAL` | **7/18** | `consumer_number`, `consumer_name`, `service_address`, `billing_period_start`, `billing_period_end`, `bill_date`, `due_date`, `current_reading`, `fixed_charges`, `energy_charges`, `total_amount` |

**Redacted files withheld (fail closed):** `aeml_grid_style.pdf` and `tsspdcl_spot_bill_photo.png`. No detector found the
consumer's name or address on these two layouts, so no redacted copy is produced and no LLM call is made (field scores
unchanged). Before this check, the photo's redacted copy still showed the name: the reason the check exists.

Remaining misses: the spot-bill photo is limited by OCR (tilted thermal print: "1819.50" read for "819.50", "USC No" split
over two lines); multi-line addresses in two-column bill layouts; a few judgement calls (Gazette Part IV week-range date).

**Real public files** (15, local only, never committed: `data/real-samples/`): 8 typed as expected; every miss fails
closed (UNKNOWN → RESTRICTED → no LLM): 640×480 BESCOM photos too small to OCR, a KSEB bill (board not configured), a
payment receipt and an Act (neither is one of the three types).
