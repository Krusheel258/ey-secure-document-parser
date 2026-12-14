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

| Document | Type | Sensitivity | Fields Matched | Redacted PDF | Time (s) | Notes |
|---|---|---|---|---|---|---|
| BESCOM (digital PDF) | `EB_BILL` | `CONFIDENTIAL` | **14 / 14** (100%) | Yes | 0.87 | 0 validation errors |
| TANGEDCO (digital PDF) | `EB_BILL` | `CONFIDENTIAL` | **14 / 14** (100%) | Yes | 0.76 | Bi-monthly period parsed |
| MSEDCL (digital PDF) | `EB_BILL` | `CONFIDENTIAL` | **14 / 14** (100%) | Yes | 0.81 | Added via 1 board entry in `rules.yaml` |
| TSSPDCL (grid layout PDF) | `EB_BILL` | `CONFIDENTIAL` | **14 / 14** (100%) | Yes | 1.06 | Column-aligned headers + 5 `other_charges` |
| TANGEDCO (noisy scan, 1.5° skew, 150 specks) | `EB_BILL` | `CONFIDENTIAL` | **11 / 14** (78.6%) | Yes | 1.80 | 3 fields degraded by synthetic OCR specks |
| TSSPDCL (PNG photo) | `EB_BILL` | `CONFIDENTIAL` | **14 / 14** (100%) | Yes | 2.96 | Auto-rotated & grid-extracted |
| TN Sale Deed (3-page digital PDF) | `SALE_DEED` | `RESTRICTED` | **12 / 12** (100%) | Yes | 1.23 | Words vs figures validated |
| KA Sale Deed (3-page digital PDF, 2 sellers) | `SALE_DEED` | `RESTRICTED` | **12 / 12** (100%) | Yes | 1.37 | Shared seller address + multi-party list |
| KA Sale Deed (`.docx`) | `SALE_DEED` | `RESTRICTED` | **12 / 12** (100%) | Yes | 1.30 | Stdlib XML → PDF pipeline |
| TN Sale Deed (3-page scanned PDF, 1.0° skew) | `SALE_DEED` | `RESTRICTED` | **12 / 12** (100%) | Yes | 4.81 | Flattened pixel redaction + re-OCR verified |
| Gazette Notification (digital PDF) | `PUBLIC_NOTICE` | `PUBLIC` | **5 / 5** (100%) | Yes | 0.44 | `Ministry of Power` extracted cleanly (`PUBLISHED BY AUTHORITY` skipped) |
| Title Verification Notice (digital PDF) | `PUBLIC_NOTICE` | `CONFIDENTIAL` | **3 / 5** (60%) | Yes | 0.50 | Newspaper notice lacks `issuing_authority` & `reference_number` (`No. 22` street address excluded) |

*Note:* Structured `CSV`/`XLSX`/`JSON` parsing is deterministic (`100%` schema fidelity; `tables` confidence `1.0`).

---

## 3. PII Detection & NER Bake-Off (`eval/ner_cases.json`, `eval/ner_bakeoff.py`)

### Production PII Pipeline (`en_core_web_trf` + Context Rules + Pattern Validators)
- **`PERSON` detection** (48 Indian names across deeds, bills, notices, gazette officers + 19 negative trap texts):
  - **Recall:** `46 / 48` (**95.83%**)
  - **Precision (vs trap texts):** `46 / 47` (**97.87%**, 1 trap false positive)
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
- **AST Import Boundary Test (`tests/test_production_hardening.py`):** Verifies no file outside `app/processing/llm/` imports LLM SDKs or HTTP client modules, and `app/domain/` imports stdlib only.

---

## 5. Measured 5-Page Scanned Document Latency (`eval/run_eval.py`)

Measured on a 5-page 150 DPI skewed scanned PDF (Apple Silicon CPU, Tesseract `eng`, `en_core_web_trf`):

| Stage | Time (s) | Share | Bottleneck |
|---|---|---|---|
| `reader.read` (projection-profile deskew + Tesseract OCR) | 3.09 s | 40% | Tesseract CPU |
| `process_text` (classify + extract + `en_core_web_trf` NER + sensitivity) | 2.42 s | 32% | Transformer NER |
| `document_redaction.redact` (pixel blanking + `scrub()` + re-OCR verify) | 2.13 s | 28% | Re-OCR verification |
| **Total 5-page scanned PDF** | **7.64 s** | **100%** | **~1.53 s / page** |
| **Baseline: 3-page digital Sale Deed PDF** | **1.54 s** | — | Text layer (`~3 ms/page`) |
