# Design decisions

What we chose, why, and what we turned down.

## Platform

| Decision | Why | Rejected |
|---|---|---|
| **Python 3.14, FastAPI, Pydantic** | Presidio, spaCy, PyMuPDF and Tesseract run in the same process | Java with Presidio as a separate service: a network call for every check |
| **One codebase, two processes (API and worker)** | Simple to run; tests enforce the module boundaries | A service per stage: raw text would cross the network |
| **One worker handles a whole document** | Raw text is never stored between stages. Add processes to scale | A queue per stage |
| **PostgreSQL for everything, queue included (pgmq)** | One dependency. Works like SQS: hidden while in progress, delivered again after a crash | Redis or Kafka: more to run for under 1 document a second. Our own jobs table (first version): more code for the same behaviour |
| **Storage behind protocols** | Tests run without a database | An ORM: plain SQL is easier to review here |

## Privacy

| Decision | Why | Rejected |
|---|---|---|
| **Find the value first, then its label** | Labels change by board and state; values keep their shape | Label rules per board |
| **Presidio, plus our own rules, plus spaCy `en_core_web_trf`** | Fewest false alarms of 5 models on Indian names | `en_core_web_lg` (more false alarms), GLiNER (slower) |
| **Tokens for most values** (`<PERSON_1>`) | The LLM can still follow who sold to whom, and an authorised user can get the original | Masks everywhere: the value is lost |
| **Aadhaar fully masked and never stored** | No rule requires showing the last 4 digits | Showing the last 4 |
| **PIN code and IFSC stay visible** | Neither points to a person on its own | Masking them |
| **How each value is hidden is set in `redaction.yaml`**, by type and level | A policy change needs no code | Fixed rules in code |
| **Every field is checked again before saving** | One forgetful extractor must not leak | Trusting each extractor |
| **The file is redacted too, then read again** | A black box over text can be copied | Overlay boxes |
| **Missing expected data blocks the document** | A bill with no name found means we missed it | Releasing it with a warning |
| **AES-256-GCM, one key per document for the vault** | Deleting a key makes its values unreadable | One key for everything |

## Sensitivity and the LLM

| Decision | Why | Rejected |
|---|---|---|
| **Type chosen by local rules; unclear means `UNKNOWN`** | The level must be known before text leaves | An LLM classifier |
| **Level = stricter of data found and data expected for the type** | A deed with no PAN found most likely means a missed PAN | Either one alone |
| **`PUBLIC` raw, `INTERNAL` and `CONFIDENTIAL` tokens, `RESTRICTED` and `UNKNOWN` nothing** | This is the brief's table | Sending redacted deeds |
| **One gateway is the only way to an LLM** | One place to check, scan, retry and log; a test enforces it | LiteLLM or instructor: the boundary would be in their code |
| **One adapter for OpenAI-compatible APIs** | Gemini, OpenAI, Ollama and vLLM all work by settings | One adapter per vendor |
| **The LLM is used only where rules fall short** (notice summary, missing bill fields) | Most documents cost nothing and give the same result every time | LLM first |
| **Prompts are versioned files; replies must match a strict schema** | Every call log says which prompt was used | Free-text replies |

## Extraction

| Decision | Why | Rejected |
|---|---|---|
| **Each electricity board is one YAML entry** | A new board needs no Python | A class per board |
| **Totals are added up; deed prices are compared with their words** | Catches OCR mistakes | Trusting the first number |
| **OCR only for pages without usable text** | Digital pages are exact and fast | OCR on every page |
| **Each field has a confidence and a source** | The brief asks for it; we state it is not a probability | One score per document |

## API

| Decision | Why | Rejected |
|---|---|---|
| **Same bytes, same document id** | Uploading twice is safe | Matching by filename |
| **Retry is one conditional `UPDATE`** | Two retries at once queue the job once | A lock inside one process |
| **Size is counted while the upload arrives** | A huge file is refused early | Checking after it is received |
| **API keys with two roles (`viewer`, `rehydrator`)** | Shows the access rules; every view of originals is audited | Company login: the production step |
| **Deletion only by retention** | This is what the brief asks for | A delete endpoint |
| **Rule files are checked at startup** | A typo stops the deploy, not a document | Finding out on the first document |
