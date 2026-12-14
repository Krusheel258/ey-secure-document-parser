# Research behind the choices

Before each technical choice we checked prior art and real documents. Each section gives the question, what we
learned, and what we built from it. Real files downloaded for study were kept outside the repository, because the
brief disqualifies real personal data. The committed samples are synthetic copies of those layouts.

## 1. Real electricity bill layouts
- **Studied:** public specimen and "know your bill" pages from BESCOM, TANGEDCO, MSEDCL, Adani (AEML), Tata Power and KSEB.
- **Learned:** modern bills use a **grid**, with the label above the value in the same column. Extra charge lines (FAC,
  wheeling, arrears) mean fixed + energy + taxes ≠ total. Spot bills use short labels (`RR No.`, `SC No.`). MSEDCL prints
  Marathi labels in a legacy font, so its text layer is junk while the values stay clean.
- **Built:** a column-overlap label search on PyMuPDF word boxes, `other_charges` in the total check, value-first
  extraction, and one list of label variants per field per board in `electricity_bill/rules.yaml`.

## 2. Sale deeds and public notices
- **Deed shape:** e-stamp page → parties (`BY AND BETWEEN`, VENDOR/PURCHASER, S/o · D/o · W/o, `aged about`,
  `residing at`, PAN, Aadhaar) → recitals → consideration in figures and words → schedule and boundaries → witnesses →
  the Sub-Registrar's endorsement (Document No. `serial/year`, stamp duty, fees).
- **Regional variants:** Tamil Nadu `Thiru/Tmt` and cents; Karnataka `Kraya Patra`, acres-guntas, Hobli; Telangana
  VENDEE, Mandal; Maharashtra `Index II`, Gat/CTS No.
- **Amounts in words:** the words-to-number libraries we found are unmaintained, so we wrote our own lakh/crore parser.
  `num2words` (pinned to `0.5.14`, because later uploads were pulled as malicious) is used only to generate synthetic words.
- **Notices:** a gazette or circular is public, but a newspaper title-verification notice or a gazette Part IV
  change-of-name notice names private people, so it must be CONFIDENTIAL. That led to the private-person markers in the classifier.
- Sources: model sale deeds published by state registration departments, egazette.gov.in, darpg.gov.in.

## 3. What makes a document Restricted
- Sale deeds always carry PAN (Income Tax Rule 114B) and usually Aadhaar, so a deed where we find neither most likely
  means a detector missed it. The level therefore takes the stricter of the PII found and the PII expected for the type.
- In the usual 4-tier data scheme (Public / Internal / Confidential / Restricted), national IDs are Restricted.
- Classifier comparison on 15 documents: rules 13/15, embeddings alone 10/15 (they can't answer "none of these"),
  hybrid 14/15 → rules first, with a local model as the future fallback stage.

## 4. Masking: the whole value or the last 4 digits
- No Indian or card rule **requires** showing the last 4 digits. DPDP 2023 asks for reasonable safeguards. RBI KYC requires
  the first 8 Aadhaar digits to be hidden and allows showing the last 4. PCI DSS treats the last 4 as the maximum shown.
  Presidio, AWS Comprehend and Google DLP hide the whole value by default.
- **Chose:** all 12 Aadhaar digits hidden and never stored. Every other identifier becomes a reversible token.

## 5. PIN code and IFSC
- On its own, neither is personal data (a postal zone, a bank branch). Combined with other data, a PIN code is a
  quasi-identifier; HIPAA Safe Harbor keeps only 3 ZIP digits. We keep both visible, because the name next to them is
  already tokenized. Cutting a PIN code to 3 digits is a one-line policy change.

## 6. Regional OCR
- Homebrew Tesseract ships only `eng`; `tesseract-lang` adds the other languages. Stock Kannada has about 8.4% character
  error rate on a 235-page benchmark; Surya about 4.0% (about 26 s/page); IndicOCR is strongest on mixed Indic and English.
- With mixed scripts, the order in `eng+kan` matters, and legacy non-Unicode fonts fail whatever the engine.
  This shaped the regional-OCR plan in DESIGN.md.

## 7. Redacting the document itself
- **Prior art:** Presidio's image redactor (OCR → analyse → fill boxes), OCRmyPDF `--force-ocr`, Dangerzone (render to pixels).
- **Chose:** true PyMuPDF redaction for digital pages (the text is removed, not covered) with metadata scrubbed; scans
  flattened to pixels; then **re-read the output** and discard it if anything sensitive is still readable.

## 8. The LLM gateway
- **Build a thin gateway; reuse small pieces.** The boundary is what gets graded, so it is our own code, not hidden
  inside LiteLLM or instructor. LLM Guard was checked and found archived.
- **Order:** policy by sensitivity → versioned prompt with the document in a delimited data block (spotlighting,
  arXiv 2403.14720) → pre-send PII scan, fail closed → call, with backoff only on 429/5xx → schema check plus one retry →
  response PII scan → log the prompt's SHA-256, never its text.
- **One OpenAI-compatible adapter** covers Gemini, OpenAI, Ollama and vLLM; the vendor is set by config.

## 9. Name detection model (bake-off)
Harness: `eval/ner_bakeoff.py` with 48 Indian names, 19 traps and real government pages.

| Model (with our honorific rules) | Names found | False alarms (19 traps) | False names per real page | ms / page |
|---|---|---|---|---|
| en_core_web_lg | 92% | 9 | 1.0 | 25 |
| **en_core_web_trf (chosen)** | **96%** | **2** | **0.0** | **154** |
| GLiNER knowledgator pii-base @0.5 | 98% | 3 | 0.3 | 238 |
| GLiNER urchade multi_pii @0.7 | 98% | 3 | 1.3 | 504 |

trf has the fewest false alarms at an acceptable speed, and an MIT licence. GLiNER is the upgrade path for new entity types.

## 10. Real government PDFs through the pipeline
- Running real gazettes, memos and the Electricity Act through the pipeline found false alarms: "Government" read as
  a PAN, dates like `02.01.2019` read as phone numbers, "addressed to" read as an address.
- **Fixed with shape checks:** a PAN must match its real structure, and a phone number must look like one.
  One 84-page Act dropped from RESTRICTED to CONFIDENTIAL once the false hits were gone.

## 11. Structure and code-review practice
- Rule YAML and prompts live **next to the code that uses them** (the pattern Presidio and Home Assistant use), loaded
  by one validated loader that fails at startup. Environment variables hold only per-deployment values.
- The review rubric we built against covers design and failure handling, the security and LLM boundary (OWASP ASVS L2,
  LLM01/LLM02), queue concurrency, tests and observability, and written trade-offs.
