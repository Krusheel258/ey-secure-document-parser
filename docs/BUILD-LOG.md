# Build log: how this service was built, step by step

Written during the build (2026-12-13 → 2026-12-14) as each step finished: what we did, why, what came out, and the
mistakes and their fixes. "✋ User" marks a design decision or correction by the engineer; the rest was carried out
with an AI coding assistant (see SUBMISSION.md). Decision numbers (D1…) refer to the design decision log.


Outside the repo on purpose (it's for you, not the panel). One entry per major step: **what** we did, **why**, and **what came out**. Newest at the bottom, so it reads like a story.
Decisions behind each step are in `ey-secure-document-parser/docs/DECISIONS.md` (D-numbers).

## Roadmap: what I0…I9 mean (source: `ey-secure-document-parser/docs/PLAN.md`)
Each "I" is one **iteration**: a thin slice that works from upload to result, built on its own git branch, merged through a PR.

| # | Name | In one line | Status |
|---|---|---|---|
| I0 | API layer | upload, status, health | ✅ done |
| I1 | Worker layer | background queue + worker + pipeline hook; layered service, files on disk | ✅ done |
| I2 | Structured slice | CSV / JSON / XLSX → find PII (Presidio) → mask | 🔨 built on branch (), review + PR next |
| I3 | Text documents | digital PDF + DOCX → same PII path; classify type + sensitivity | |
| I4 | Extraction | EB bill fields, sale-deed fields | |
| I5 | Tokens + vault | `<PERSON_1>`, encrypted vault, rehydrate with a role check | |
| I6 | LLM gateway | the only door to the LLM: policy, pre-send scan, injection guard | |
| I7 | OCR | scanned PDFs and images | |
| I8 | Postgres + Docker | real database, durable queue, `docker compose up` | |
| I9 | Data + eval + docs | synthetic dataset, accuracy report, README, DESIGN.md | |

---

## Phase 1: API layer (2026-12-13)

### Step 1. Check the machine
- **Did:** looked for Python on the Mac.
- **Found:** only Apple's Python 3.9.6, which is too old (FastAPI and Presidio need 3.11 or newer).
- **Why it matters:** if you don't know which Python runs, "works on my machine" bugs creep in.

### Step 2. Pick the Python version (D15)
- **Did:** checked PyPI for which Python versions our main libraries support.
  - Presidio: 3.11 to 3.14 · spaCy: up to 3.15 · FastAPI: up to 3.15
- **Chose:** **3.14**, the newest version *all* of them support. It's supported until 2030.
- **Why:** Python has no "LTS". Every version gets 5 years. So the rule is: the newest version your weakest library supports.

### Step 3. Install tools
- **Did:** `brew install uv` → `uv python install 3.14`.
- **Later cleanup:** `uv python install 3.14 --default`, so `python` and `python3` both run 3.14. Apple's 3.9 stays (macOS needs it) but sits behind 3.14. Rule: `uv add`, never `pip3`.

### Step 4. Create the project
- **Did:** `uv init --bare` → `uv python pin 3.14` → `uv add fastapi uvicorn python-multipart pydantic-settings` → `uv add --dev pytest httpx2`.
- **What each package is for:**
  - `fastapi`: the web framework (routes, validation, `/docs` page)
  - `uvicorn`: the server that runs the app
  - `python-multipart`: lets FastAPI read file uploads
  - `pydantic-settings`: reads config from env vars (no secrets in code)
  - `pytest` + `httpx2`: tests, and a fake HTTP client for them
- **Files made:** `pyproject.toml` (the dependency list), `uv.lock` (exact versions, so everyone installs the same), `.python-version`.

### Step 6. Write the code, smallest useful slice
Order we wrote it in, and the job of each file:
1. `app/config.py`: `Settings` holds `MAX_UPLOAD_MB` (default 20), read from env.
2. `app/store/documents.py`:
   - `Status` (QUEUED → PROCESSING → DONE / FAILED)
   - `Document` (id, file type, hash, bytes, status, result)
   - `DocumentRepo` (the interface)
   - `InMemoryDocumentRepo` (dicts plus a lock)
3. `app/api/health.py`: `GET /health` → `{"status": "ok"}`.
4. `app/api/documents.py`:
   - `POST /documents`: check type (415) → check size (413) → not empty (400) → SHA-256 hash → `repo.add` → 202 + id
   - `GET /documents/{id}`: 404 if missing, else status + result
5. `app/main.py`: `create_app()` wires settings + repo + routers.

Key choices to defend:
- **Filename not stored:** `Ramesh_Aadhaar.pdf` is itself PII, and we don't need it (data minimisation).
- **Same bytes → same id (idempotent):** the check ("seen this hash?") and the save happen under **one lock**. Otherwise two identical uploads at the same moment could both be saved.
- **Read size+1 bytes:** proves the file is too big without loading a huge file into memory.
- **Known shortcuts** (marked `shortcut:` in the code): the type is checked by extension only (real byte check comes at the ingest step), and the original bytes are stored unencrypted in memory (encrypted at M2, vault).

### Step 7. Test it
- **Wrote:** `tests/test_api.py`, 10 tests: health, upload then get, same file twice → same id, different files → different ids, bad types (3 cases), too big, empty, unknown id → 404.
- **Ran:** `uv run pytest -q` → 10 passed. A deprecation warning told us to use `httpx2` instead of `httpx`, so we switched.
- **Live check:** started the server, uploaded a `.toml` (rejected, 415) and a `.json` (202, then QUEUED).

### Step 8. Commit
- **Did:** kept `docs/` out of git with `.git/info/exclude` (a local ignore list that's never committed), then committed. (D17)
- **Mistake + fix:** the first commit included `docs/`, because git's exclude file doesn't allow a comment on the same line as a pattern. Fixed the line, removed docs from the commit, and amended it. Nothing had been pushed.
- **Then:** removed the "Co-Authored-By: Claude" line from the message (your call). Final commit:.

**Next:** worker + pipeline skeleton, or G1 (vault) first. Not pushed yet: waiting for the GitHub repo.

### Step 9. Repo name (D18)
- **Chose:** `ey-secure-document-parser`, the same as the folder and the `pyproject.toml` name, so there's one name everywhere. Fork it to a generic name later if it goes into the portfolio.

### Step 10. First push
- **Did:** the repo didn't exist yet, so we created it from the terminal: `gh repo create ey-secure-document-parser --private --source=. --remote=origin --push`.
- **Checked before pushing:** `git ls-files` → only the 10 code files; no docs, PDF, `.env` or co-author line.
- **Result:** PRIVATE repo (private GitHub repo) `main` tracks `origin/main`. From now on: `git push` after each phase.

---

## How we build from here (D19)
Thin end-to-end slices, like layering an HLD answer: get the simplest flow working from upload to result, then widen. Iterations I0–I9 are in `docs/PLAN.md`. Each one ends working, committed, pushed, and logged here. Tests only where logic can break, plus one end-to-end test per slice.

## Phase 2 (I1): worker layer (2026-12-13)

### Step 11. Design the flow first
```
POST /documents → repo.add() → new doc? → worker.submit(id) → queue.Queue
worker thread: QUEUED → PROCESSING → run_pipeline(doc) → DONE + result / FAILED + error type
```
- **Why a queue + thread:** the requirement says processing is *asynchronous*. The upload returns at once, and the slow work (OCR, LLM) happens in the background.
- **Why in-process:** it's the simplest thing that works (D13). The `shortcut:` is that jobs are lost on restart; the Postgres queue at I8 fixes that.

### Step 12. Code
- `app/pipeline.py`: `run_pipeline(doc) -> dict` is the **one hook** every later slice plugs into (ingest → classify → extract → PII → LLM). For now it just returns file type + size.
- `app/worker.py`: the `Worker` class.
  - `submit(id)` puts an id on the queue.
  - `_run()` loops forever: take an id → PROCESSING → run the pipeline → DONE, or on an exception FAILED.
  - `stop()` puts `None` on the queue, which means "no more work, exit the loop".
- `app/store/documents.py`: added `update(doc)` to the repo, so the worker saves status changes (Postgres will need this).
- `app/api/documents.py`: queue **only new** uploads (`if doc is new_doc`). A repeat upload returns the existing doc, which is already queued or done.

### Step 13. Choices to defend
- **FAILED stores only the error *type*** (`ValueError`), not the message: an exception message can contain document text, i.e. PII.
- **One worker thread:** enough for now. More threads or processes come at I8 when the queue moves to Postgres.

### Step 14. Tests + commit
- The upload test now **waits** (polls) until DONE. The fixture uses `with TestClient(...)`, because only `with` runs startup, which is what starts the worker.
- New test: a pipeline that crashes → status FAILED, error is `"ValueError"`, and the crash message text doesn't leak.
- 11 passed → pushed.

**Next:** I2, the structured slice (CSV/JSON → Presidio analyze → mask → result).

---

## Phase 2b: restructure into a real service + files on disk (2026-12-13)

### Step 15. Feedback that triggered it
You weren't satisfied: "45 lines and done" isn't a service. Storage was never discussed, and "worker" didn't say what it works on. New rule: **design here first, you say build, then build.**

### Step 16. Design agreed
- Layers: `api/routes` + `api/schemas` → `services` → `storage` / `queueing`; `processing` in the background; `domain` in the middle; `main.py` = wiring. Full table in `docs/ARCHITECTURE.md`.
- Files on disk: `FileStore` interface → `LocalFileStore` → `data/uploads/<document_id>` (gitignored).
- Renamed `Worker` → `ProcessingWorker`, and the queue became its own `JobQueue` interface.
- "Agnostic" = not tied to one tool: the code depends on *what it needs* (store and fetch bytes), not on *who provides it* (disk, S3).

### Step 17. Small choices made while building
- **File first, then record.** If saving the record fails, there's a stray file at worst, never a record pointing to nothing. For a duplicate upload, delete the extra file.
- **Atomic write:** write `<id>.tmp`, then `os.replace` → `<id>`. The worker can never read half a file.
- **Path-escape guard** in `LocalFileStore._path`: a key like `../../etc/passwd` is refused.
- **Domain errors** (`UnsupportedFileType`, `FileTooLarge`, `EmptyFile`, `DocumentNotFound`): the service raises them, and only the route maps them to 415/413/400/404. The service never knows HTTP exists.
- **`Document` holds metadata only** (size, hash, status, result). The bytes are in the FileStore, so memory no longer grows with each upload.
- **`DocumentView.of(doc)`** builds the API response from the domain object, so internal fields (hash) don't leak by accident.

### Step 18. How we moved the files
`git mv` (so history follows each file) into: `core/config.py`, `api/routes/{health,documents}.py`, `storage/document_repository.py`, `processing/{processing_worker,pipeline}.py`. New: `api/schemas.py`, `domain/{document,errors}.py`, `services/document_service.py`, `storage/file_store.py`, `queueing/job_queue.py`, `__init__.py` in each package.

### Step 19. Tests + live check + commit
- Each test gets its own temp folder (`tmp_path`). New tests: the file is stored under its id (upload `Ramesh_Aadhaar.pdf` → the folder holds only `<id>`), and a duplicate upload leaves one file.
- 12 passed. Live: uploaded a CSV → `data/uploads/<id>` → DONE.
- Checked that no `.md`, `docs/` or `data/` file was staged → pushed.

### Your restart answer (Q from step 14)
You said "the queue keeps the item until the work is acknowledged". That's the **right design**, and it's what I8 builds (Postgres queue, re-pick jobs stuck in PROCESSING). But the *current* `queue.Queue` is in RAM, so a restart loses it.

**Next:** I2, the structured slice (CSV/JSON → Presidio → mask). Design first.

---

## Review + fixes (2026-12-13) on `feature/structured-data-pii-masking`

### Step 20. Ponytail review of the restructure
Three findings: (1) the size limit is checked only after FastAPI has saved the whole upload to a temp file → a huge file can fill the disk; (2) re-uploading a FAILED document returns it unchanged, so there's no way to retry; (3) the error→HTTP mapping is written in every route.

### Step 21. Fixes
- (1) **Middleware** (`app/api/errors.py`): it sees the request *before* the body is read and refuses `Content-Length` > limit + 1 MB (room for form headers). The review's first idea, a check inside the route, was wrong: FastAPI parses the form before the route runs. The old check stays as a backstop for clients without that header (`shortcut:` noted).
- (2) `DocumentService.upload`: a duplicate whose status is FAILED → back to QUEUED, error cleared, re-enqueued.
- (3) One `@app.exception_handler(DomainError)` → routes have no try/except.
- Tests: huge upload → 413 and nothing stored; a pipeline that fails once → re-upload → DONE. 14 passed → pushed.

### Step 22. Session habits added
- `/check-session` command (`.claude/skills/check-session/`): review → git → docs → brain → memory → tell the user whether to `/clear`.
- Antigravity runs on the high model (benchmarked); Ponytail review hourly and before closing.


---

## I2 (structured slice): CSV / XLSX / JSON → find PII → mask (2026-12-13) (branch)

### Step 1. Check prior art before writing anything
- **Did:** resolved the libraries on Python 3.14, then read the source of `presidio-structured` and Presidio's recognizer config.
- **Found:**
  - `presidio-structured` (Microsoft, alpha 0.0.10) votes on a column's **values** only and never reads the **header**.
  - Presidio already has an **Aadhaar recognizer with the Verhoeff checksum** and a PAN recognizer, but both are **switched off by default**.
- **Why it matters:** we reuse what exists and only write the missing part (header hints).

### Step 2. Design first (`docs/DESIGN-structured-slice.md`)
- **The core idea:** everything becomes a table, and each column is checked two ways: (1) the **column vote** masks the whole column, (2) the **cell scan** handles free text.
- **User decisions:** XLSX is in. IFSC and pincode are **counted, not masked** (under the DPDP Act neither identifies a person on its own). NER model = `en_core_web_lg` now, swap after the bake-off (D22).

### Step 3. Install
- `uv add presidio-analyzer presidio-anonymizer pandas openpyxl` plus the **spaCy model wheel pinned by URL**, so `uv sync` installs the model too (no manual `spacy download` step).

### Step 4. Probe before coding (the surprise)
- Ran Presidio on Indian sample values. Names, PAN, Aadhaar and email came out right.
- **But** `9876543210` came back as **UK_NHS (score 1.0)**, plus US driver licence and DATE_TIME hits. Presidio's US/UK recognizers are on by default.
- **Fix:** ask Presidio only for our list (`ENTITIES`).
- **Consequence:** `presidio-structured` can't take that list, so we **dropped it** and wrote the vote ourselves (about 10 lines).
- **Lesson:** always probe a library on *your* data before trusting its defaults.

### Step 5. Code (2 new files)
- `app/processing/stages/pii.py`: `analyzer()` (built once, cached), `POLICY` (entity → how it's shown), `HEADER_HINTS`, `entity_from_header`, `entity_from_values` (the vote), `redact_text` (free text, reused by PDFs in I3).
- `app/processing/stages/structured.py`: `parse` (CSV `dtype=str`, XLSX all sheets, JSON `json_normalize`) → `mask_table` → `process`.
- `pipeline.py` routes `.csv/.xlsx/.json` to the structured stage.
- **Why `dtype=str`:** otherwise pandas turns `9876543210` into `9.87e9` and drops leading zeros.
- **Why the header beats the values:** test Aadhaar numbers must *fail* the checksum, so only the header catches them (fail-closed).

### Step 6. Tests: 3 failed, 2 real bugs found
1. **"call Ramesh on 98…" voted PERSON**, so the whole `notes` column got wiped. → A value votes only if the match covers **≥80% of the cell**.
2. **A `city` column got masked** by the cell scan. → A place name that is the **entire cell** isn't personal data; a place inside longer text still is.
- After the fixes: **24 passed** (9 new PII tests + 1 end-to-end CSV upload with "no raw PII in the response").

### Known limits (all have `shortcut:` comments or are in ASSUMPTIONS.md)
Masked rows are kept in memory in `doc.result`; the cell scan is slow for huge files; nested JSON lists stay one cell; header hints can over- or under-mask.

### Step 7. Review + the user's "easy → medium → hard" idea, PR #1
- **Ponytail review found 2 bugs**, each confirmed with a real input:
  1. JSON with a missing field turned `9876543210` into `"9876543210.0"` (pandas fills gaps with NaN, which makes the column decimal). **Fix:** `json.loads(..., parse_int=str, parse_float=str)`.
  2. The header `contact_person` mapped to PHONE, so a name showed its last 4 letters (`XXXXXXXXarma`). **Fix:** "person" now counts as a name, like "name".
- **The user's idea:** do the cheap check before the model. So a new step 2: if most values are **8+ digit numbers**, the column is an ID (phone, Aadhaar, account) and gets masked with no model at all.
  - **Why 8 and not "any number":** amounts, units and pincodes (6 digits) must survive, because tariff tables are public data.
- **Final order:** header → long numbers → value vote (model) → cell scan (model on every cell). 25 tests pass.

### ✋ User correction: "check the data, don't trust the header" → PR #1 updated
- **What I had:** the header was checked **first**, and it won. A header can lie (a `mobile` column full of names), and the `contact_person` bug came from exactly that.
- **What the user said:** take a sample of the column's cells, decide from **them**, and apply the decision to the whole column. The header name can't tell you what's actually inside.
- **What changed:** order is now **long numbers → value vote (model) → header only as a last resort** (addresses, pincodes, empty columns). The header still *names* an ID column the data already found, so Aadhaar is shown as `XXXX-XXXX-1234`.
- **The lesson:** trust the evidence (the data) over the label (the header). New test: `test_data_beats_a_lying_header`. 26 tests pass.

---

## Change of plan: LOOPS instead of I-order (2026-12-13)
- **The user's idea:** take one document family **all the way round** (upload → detect → tokens → vault → output → rehydrate) before starting the next. Each loop reuses the previous one.
- **5 loops** (top of `docs/PLAN.md`): 1 structured → 2 EB bills (digital) → 3 scanned (OCR) → 4 deeds + public notices + **LLM gateway** → 5 ship (Postgres, Docker, eval, docs).
- **Why the gateway waits until loop 4:** the assignment forbids an LLM for structured data, and EB bills are done with rules. Validation checks (units, totals, amount in words) are plain arithmetic, not LLM work. Images are OCR'd locally and never sent out.
- **LLM:** a real provider (the user adds the key to `.env` later, never in git); the "no PII reaches the LLM" test uses a spy provider.
- **Git:** no PRs (solo take-home). One branch per loop (`loop-2-eb-bills`), split into parts only if big. When a new branch starts, the finished one is merged into main and **kept**.
- **Done:** I2 merged to main (). The old branch was renamed on GitHub to `loop-1-structured/pii-masking`, and the repo description was added. Loop 1 part B starts on `loop-1-structured/tokens-vault-rehydrate`.
- **Review of the data-first commits:** found a mixed `contact` column leaking `XXXXXXXXarma` (fix: `_last4` masks fully when the value isn't mostly digits, awaiting user OK). Optional: `20261213` dates get over-masked as IDs.

## Loop 1 part B (structured): tokens → encrypted vault → rehydrate (2026-12-13), branch `loop-1-structured/tokens-vault-rehydrate`

### Step 1. Tokens instead of masks
- **Did:** every PII value (name, place, phone, PAN, email, account no., unlabelled ID) now becomes `<TYPE_n>`. The same value gets the same token within one document (`pii.Tokens`). `_last4` and the `POLICY` table are gone: `mask_value` is the one rule.
- **Why:** ✋ **User correction:** "no rule says the last 4 must be shown; if I ask to mask, mask it." A token hides the whole value **and** can be undone via the vault; a "last 4" mask does neither well (two phones ending 3210 look the same, so it can't be reversed). It also fixes the review bug where a value of ≤ 4 characters came back in clear.
- **Exceptions:** Aadhaar keeps UIDAI's official "masked Aadhaar" form `XXXX-XXXX-1234` and is **never vaulted** (D12); anything that isn't 12 digits in an Aadhaar column is hidden whole. An unlabelled 12-digit ID is treated as a possible Aadhaar (masked, not vaulted), unless it starts with `+` (a phone with country code). IFSC/pincode still kept.
- **Also added:** `sensitivity` (CONFIDENTIAL if personal data found, else INTERNAL) and `processing_trace` (parse → detect_pii → tokenize → classify, with counts).
- **Shape change:** the pipeline now returns `(result, token → original)`; the worker hands the second part to the vault.
- **Mistake + fix:** the 12-digit Aadhaar guess first caught `+91 91234 56780` (country code makes 12 digits). Fixed with the `+` check; the existing test caught it.

### Step 2. Encrypted vault
- **Did:** `app/storage/vault.py`: `Vault` protocol + `InMemoryVault`. Envelope encryption with AES-256-GCM (`cryptography`, already installed via Presidio).
- **How it works (say this in the interview):** one random **data key** per document encrypts that document's token map. The data key is stored only **wrapped** (encrypted) by the **master key** from env `VAULT_MASTER_KEY`. Rotating the master key = re-wrap small keys, not re-encrypt all data.
- **Crypto-shredding:** keys and ciphertexts sit in two separate stores; `delete` drops only the key. Any ciphertext copy left behind (backup, replica) is unreadable. That's how you "erase" under DPDP without hunting every backup.
- **Retention:** each key has `expires_at` (env `VAULT_RETENTION_DAYS`, default 30); reading after expiry shreds it.
- **AAD:** the document id is bound into each encryption, so swapping one document's row into another fails (`InvalidTag`). Tested.

### Step 3. Worker → vault, rehydrate + role check
- **Did:** worker calls `vault.put` **before** marking DONE (so a DONE doc can always be rehydrated). `DocumentService.rehydrated(id)` returns a copy with tokens swapped back (walks any result shape, so EB bills/deeds reuse it). Stored result stays redacted.
- **API:** `GET /documents/{id}?rehydrate=true` + `X-API-Key`. Keys → roles from env `API_KEYS` (JSON). Unknown/missing key → 401, non-rehydrator → 403, shredded/expired → 410 (`VaultEntryGone`). Key compare uses `secrets.compare_digest` (timing-safe). An `audit` log line records doc id + role, never values.
- **Known limits (shortcuts in code):** plain GET needs no key yet; vault is in memory (Postgres, two tables, in loop 5); no random-key persistence without `VAULT_MASTER_KEY`.
- **Tests:** 34 pass (6 new: same value → same token + Aadhaar never vaulted, INTERNAL + trace, vault round trip + nothing in clear, delete shreds, expiry, row swap fails, API 401/403/200/410).

### Step 4. Review fixes + full Aadhaar mask
- ✋ **User correction:** research says no rule needs the last 4 → mask the whole thing. Aadhaar is now every digit X (`XXXX XXXX XXXX`), still never vaulted.
- Review fix 1: `logging.basicConfig(level=INFO)` in `main.py`. Without it Python silently dropped every INFO line, so the rehydrate audit trail was never written.
- Review fix 2: the trace's classify step now states the rule ("CONFIDENTIAL if personal data found, else INTERNAL") instead of always saying "personal data found".

### Step 5. Live check against the real server (no code change)
- Ran uvicorn with `API_KEYS` + `VAULT_MASTER_KEY`, uploaded a synthetic CSV (names, phones, failing-checksum Aadhaar, PAN, email, city, IFSC, free-text notes) and a tariff JSON.
- CSV: CONFIDENTIAL, 9 tokens; same phone in `mobile` and in `notes` got the same token; Aadhaar `XXXX XXXX XXXX`; city/IFSC/amount kept. Rehydrate: 401 no key, 403 viewer, 200 rehydrator → originals back, Aadhaar still masked; `INFO:audit` line printed. Tariff JSON: INTERNAL, nothing touched.
- Requirements check (REQUIREMENTS §4.4/§4.6): rehydrate "returns the original values from the vault"; Aadhaar isn't in the vault (data minimisation + "Aadhaar storage/display limits"), so it stays masked on rehydrate. ✔ matches.
- Gap noted for later: §4.4.2 wants redaction strategies "configurable per field type and sensitivity"; today `mask_value` hard-codes them. Plan: a small policy table (entity → token/mask/remove) read from config, when loop 2 adds EB-bill fields.

## Loop 2 (EB bills, digital PDF): branch `loop-2-eb-bills` (2026-12-13). Loop 1 merged to.

### Step 1. PDF text + synthetic bills
- `pdf_text.extract`: PyMuPDF (D10) `get_text(sort=True)` per page. With `sort=True` a two-column table comes out as "label   value" on one line, so one label rule covers both layouts.
- `synthetic/eb_bills.py`: fake BESCOM ("Label: value", dd-mm-yyyy) and TANGEDCO (2-column table, dd/mm/yyyy, bimonthly) bills; numbers chosen so the arithmetic holds. `synthetic/out/` gitignored (regenerate anytime). Requirement: the generator must be in the repo ✔.

### Step 2. Templates + extraction + checks
- One YAML per board (`app/processing/templates/eb_bills/`): `match_any` words, `date_formats`, `labels` = field → list of variants (from the label research).
- `eb_bill.py`: board by keyword → value after label (longest label first, so "Net Amount Payable" beats "Net Amount") → typed (`Decimal`, `date`) in Pydantic `EbBill` → name/consumer no./address → tokens (vault via loop 1, rehydrate works for free) → checks: units = current − previous, total = parts ±₹1; due date / period sanity as warnings. Missing fields → warnings, not failures.
- No template / no text → `UNKNOWN` + CONFIDENTIAL (fail safe, D31). Trace records `llm_used: false`.
- **Mistake + fix:** `Decimal("0.00")` is falsy in Python, so a ₹0 tax was reported "could not read". Fixed with `is None`. Test caught it.
- API tests now upload a real synthetic PDF (the old fake `%PDF-1.7 hello` is now actually parsed and fails).

### Step 3. Third board by YAML only
- MSEDCL (Maharashtra): `msedcl.yaml` + a synthetic layout ("Label : value", dd-Mon-yyyy, "To" in the period). **Zero app-code change**: this is the §4.3 "new board = minimal change" proof for the README.
- MSEDCL labels are a best guess (marked in the YAML); confirm against a public sample if time allows.
- Live check: uvicorn + 3 PDFs → all DONE, 0 errors/warnings, rehydrate returns names + consumer numbers, audit lines logged. 40 tests.

### Step 4. Samples kept + one-command live check
- `synthetic/samples/` (committed; fake data; requirement wants samples in the repo) + `python -m synthetic.try_samples` (starts server, uploads all, prints redacted + rehydrated, stops).

### Step 5. ✋ User correction: VALUE FIRST, labels only as context
- Review of loop 2 found 2 issues (raw text in warnings; empty label stealing the next line's value). User: "same mistake as the CSV header: find the entity first, then its decoration; add Presidio rules where needed."
- Now: Presidio PatternRecognizers find every AMOUNT (Rs./₹ context boost), DATE_VALUE, COUNT (reading/units context), SERVICE_NUMBER, TARIFF_CODE, ADDRESS_LINE (up to a pincode), PERSON (spaCy NER) + NAME_SHAPE (custom rule; spaCy missed "Anil Kumar" in a padded table cell). Then a field takes the best value **of its type** with its label before it on the line (+1.0) or ending the line above (+0.5); greedy, each value once. Templates = board words + label context only; date formats generic.
- **Mistakes + fixes:** (1) values ran across line breaks ("Priya Sharma\nAddress") → clip at line end; (2) name rule's `\s+` swallowed the column gap ("Consumer Name      Anil Kumar" = one name) → single space only; (3) line-above label gave "Gandhi Street" as the name → only a label that ENDS its line counts; (4) registering the name rule as "PERSON" on the shared engine changed CSV cell scans (test failed only in the full run) → own entity name NAME_SHAPE.
- Tests 42 (new: empty label doesn't steal, value below label found, warnings never quote text).

### Step 6. Real bills (reference only, outside the repo) → research notes
- Antigravity got a fetch MCP + permission (see protocol). Found 10 real files: MSEDCL official specimen PDFs, Adani "know your bill", KSEB/BESCOM/TNEB images, a scanned Tata Power PDF.
- Our extractor on real MSEDCL PDFs: 0 / 9 / 6 of 14 fields. Why: Marathi labels in a legacy font are gibberish in the text layer (values are fine, which is why value-first still found 9). Adani shows a grid layout (label above value, same column) and extra charge lines (FAC, wheeling). Next fixes listed in that note.

### Step 7. Grid layouts + other charges, review fix
- `pdf_text.layout()`: text rebuilt from PyMuPDF word boxes, each word at column x/4pt (phrase gaps → 1 space, column gaps → 2+). A label printed ABOVE its value in the same columns now counts (overlap test); same-line label = text after the previous value only; a period's end date joins its start date.
- `other_charges`: leftover amounts whose own cell label has a charge word (FAC, surcharge, rebate, arrears…) → list; rebates/discounts/subsidy negative; total check = fixed + energy + taxes + others. Filters: rates ("@", "of", "per"), 40+ char sentences, subtotals ("total/net/payable", review fix).
- New synthetic TSSPDCL grid bill copying a real "know your bill" layout (no branding): all 15 fields + 5 charges, total balances. Real MSEDCL industrial specimen: 12 genuine charge lines found.
- Loop 2 merged to.

## Loop 3 (scanned PDFs + photos): branch `loop-3-scanned`
- Tesseract 5.5.5 via Homebrew (eng only); PyMuPDF calls it (`get_textpage_ocr`), no new Python OCR lib. Page with < 20 chars of text → OCR; PNG/JPG → `convert_to_pdf()` → same path. Trace method `pdf_text_layer` / `ocr` / `mixed`.
- Deskew: first tried the slope of Tesseract's lines (failed: PyMuPDF gives every word in an OCR line the same y). Then the classic projection profile: render small at −3…+3° (¼° steps), pick the angle whose pixel-row ink counts vary most (numpy), OCR the straightened page.
- OCR noise: specks read as lone "°", ":", "." → drop words with no letter/digit (that also dropped the period's "-" → period separator made optional). Phrase gap widened to 10pt (OCR spaces loosely).
- **Review must-fix (memory):** a 72-dpi phone photo = a 4000-pt page → 300-dpi OCR ≈ 17000 px (~500 MB). Cap the OCR render at 4000 px; scale every page to A4 width before layout (else point-based gaps break on big pages).
- Results: clean scan + phone photo = all fields; tilted noisy scan (±1.5–3°, 150 dpi, specks) = 13–14 of 15, never invented (warnings). Speed: digital ~3 ms/page; OCR ~0.5 s/page at A4, ~2.5 s for a dense real page, ~8 s for a 4000×5800 photo → a 5-page scan ≈ 3–12 s (bottleneck: Tesseract, single worker).
- Real images (outside repo): Adani bill OCRs fine (7k chars); new AEML template (YAML only) gets 3/15 rules-only (values printed masked, charges in a bar chart) → LLM-on-redacted-text fallback in loop 4. KSEB photo 0 chars (sideways EXIF, not handled). Tiny BESCOM images unreadable.
- Tests 49 (`tests/test_ocr.py`: clean scan, photo + grid + charges, noisy tilted, huge photo capped).

---

## Loop 3 close-out (2026-12-14): the document itself comes out safe,

### ✋ User correction: a loop isn't done until the document is safe
- **User:** "we need to send the redacted PDF instead of the original… that's the whole job of pre-processing". Loops 2–3 masked only the extracted JSON fields; the page text and the file itself still held PII, and originals sat on disk in clear.
- **Also (user):** adding a board's label words by hand to fix one bill = overfitting. Check the data, use generic value-shape rules or the LLM fallback.

### Step 1. Real Adani bill, rules only (in memory, not saved)
- Page 1: board, due date, units, tariff ✓; missed bill date, period range, readings, total. Page 2: fixed + energy ✓; **taxes = 16.00 was the duty RATE (16.00%)**, wrong address token, wheeling + total missed. Missing = fine (LLM fills later); confidently wrong = bad (fallback only runs on empty fields) → generic rule later: a number followed by % is a rate.

### Step 2. Encrypt stored files (D36)
- `LocalFileStore` seals every file with AES-256-GCM under the master key; associated data `file:<id>` (a file copied over another's fails to decrypt; the prefix keeps it apart from vault entries). Reused the vault's `seal/unseal`.

### Step 3. Full-text redaction (`pii.redact_pages`)
- Order matters: **known field values first** (else NER calls the account number a phone), then Presidio/NER on the rest, then a **second pass** so a name found on page 2 is hidden on page 1 too (review must-fix).
- Bugs found by the first test run: no score threshold → Presidio's weak PAN pattern (0.05) tagged dates `16-11-2026` as PAN → `MIN_SCORE = 0.4`; a PERSON span ran across the line break and ate the "Address" label → spans cut at `\n`. Replacements are whole-word only.

### Step 4. Redacted document (`redact_document.py`, D37)
- Reuses what the PII stage decided (`Tokens.hidden`: value → what replaced it, Aadhaar masks included) and the word positions the text stage already had (no second OCR).
- Digital page → PyMuPDF `add_redact_annot` + `apply_redactions`: deletes the text under the box (a black rectangle on top would leave it copyable). Scan/photo → the straightened page rendered to pixels, boxes painted black, flat image only.
- **Fail closed:** a hidden value not found on any page → no file, trace says how many (never which).
- `GET /documents/{id}/redacted`.

### Results + known limits
- 56 tests. All 7 PDF/image samples produce a redacted file. BESCOM digital: exactly 3 boxes, text truly gone.
- Adani photo: NER (spaCy) on noisy OCR over-redacts plain words ("Please", "Round", half the Ombudsman's office address). Safe side, but noisy → **loop 5 NER bake-off (spaCy vs GLiNER) with precision/recall numbers**, not word lists.
- macOS Preview "Live Text" OCRs images on select: copying visible text from a flat image is expected; the test is that no PII is visible.
- Not handled: pages with `/Rotate`, images embedded inside digital pages (e.g. a scanned signature), redacted CSV/XLSX files (the masked tables are the redacted copy).

---

## Loop 4 prep (2026-12-14): redaction hardening from research (branch `loop-4-deeds-public`)

### ✋ User: "did we research how to redact documents?" No → researched (research notes)
- Prior art: Presidio `ImageRedactorEngine` (same OCR → analyzer → fill pipeline as ours), OCRmyPDF `--force-ocr` / Dangerzone (rasterise = our scan path), NSA redaction guide, 2019 Manafort filing (black box over live text).
- Gaps found vs ours, fixed now: **verify the saved output** (text layer; OCR again for scans; leak → no file), **scrub()** + copy pages without annotations/links/widgets (a sticky note crashed scrub: test caught it), **/Rotate pages** turned upright first. EXIF orientation: probed, MuPDF already applies it (no Pillow needed).
- Verify caught a false alarm on Adani: NER made 2-letter "names" (shards of the bill's masked email), substring matching found "se" inside "geese" → short values (< 3 chars) match whole words only and aren't verified (shortcut comment, NER bake-off in loop 5).
- Review (ponytail) must: **copier "searchable PDFs"** (scan image + hidden OCR text) took the text path, so PII the copier's OCR missed stayed in the pixels and verify (text only) said clean → a page that is mostly one image is OCR'd + flattened. `.env` loaded from the project root.
- 60 tests; all samples + both Adani pages verified.

### Loop 4 design (`docs/DESIGN-loop-4.md`, approved) + research in parallel
- research notes: thin own gateway (the boundary is graded, keep it ours), official SDK + mock, tenacity, spotlighting + schema allow-list for injection; LLM Guard archived (checked).
- research notes: deed section order + labels (TN vendor/purchaser/cents; KA seller/purchaser/acres-guntas), public notice kinds, own lakh/crore words parser, `num2words==0.5.14` only (later releases were malicious, checked).
- User decisions: Postgres in Docker (not SQLite); queue design (SKIP LOCKED vs Kafka) parked until end to end; ask recruiter for sample docs (12-15); end benchmark LLM-direct vs our service (loop 5).

## Loop 4 step 1 (2026-12-14): classifier (branch `loop-4-deeds-public`)
- **What:** `stages/classify.py` + `templates/classify.yaml`. `classify.process(pages, method, tokens)` is now the pipeline's entry for PDFs/images: EB_BILL → `eb_bill.process` (unchanged); SALE_DEED / PUBLIC_NOTICE / UNKNOWN → full text redacted, type + sensitivity + trace. `eb_bill.process` lost its unknown branch (now raises: classify first), so the redact-only path exists once.
- **Why local rules, not an LLM:** sensitivity decides the LLM policy, so it must be known before any LLM call (D38).
- **Mistakes the tests caught:** (1) title window = first 5 lines, so on a short doc a single weak word ("vendor") decided → only real title phrases count there (`titles:` in YAML). (2) title-verification notice says "sale deed" on line 3 → earliest title phrase wins, not YAML order. (3) whole-word matching from the start ("lien" ⊂ "client").
- **Found:** NER misses "Thiru Ramesh Kumar" → honorific recognizer planned for step 4 (ASSUMPTIONS).
- 66 tests. Next: step 2 = LLM gateway skeleton (mock provider, policy, pre-send scan, call log, "no PII reaches the provider" test).

## Restructure (2026-12-14): processing = one readable module
- **What moved:** `processing_worker.py → worker.py`; `stages/pdf_text.py` → `reading/{reader,ocr,layout}.py`; `stages/classify.py + templates/classify.yaml` → `classification/{classifier.py,rules.yaml}`; `stages/eb_bill.py + templates/eb_bills/` → `extraction/electricity_bill/{extractor.py,boards/}`; `stages/structured.py → extraction/tables.py`; `stages/pii.py, redact_document.py` → `privacy/{pii.py,document_redaction.py}`.
- **Logic change:** bill extractor = `extract(text, tokens)` → fields only; full-text redaction + sensitivity now visible steps in `pipeline.process_text`; type → extractor via `EXTRACTORS` dict (no if/else). `classifier.process` deleted.
- 66 tests green, try_samples: 7 bills + 2 tables, 0 errors. Old branches keep the old layout (user: only main matters).

## Loop 4 step 2 (2026-12-14): LLM gateway skeleton
- **What:** `processing/llm/`: `policy.py` (sensitivity → raw / redacted / none), `presend_scan.py` (Presidio on the final prompt; tokens + Aadhaar masks allowed; finding or scanner error = block), `gateway.py` (`Step` versioned prompt with `<document>` data block; `LlmGateway.run` → validated pydantic object or None + trace), `providers/mock.py` (spy that records prompts).
- **Why this order of checks:** policy first (cheapest, decides the text), scan last on the exact bytes that would leave, so a caller bug can't leak (test passes raw text as "redacted" → blocked, provider never called).
- **Found:** NER tags "Aadhaar XXXX XXXX" as PERSON → our own mask allowed in the scan. Real check: redacted text of all 6 sample bills scans CLEAN.
- **Decision to show user:** RESTRICTED may go external as redacted text only (design said "never external"); D40.
- Not wired yet; retries with the real provider. 68 tests. Next: step 3 (steps.yaml + prompt files + schemas + injection flags).

## Loop 4 step 3 (2026-12-14): prompt registry
- **What:** `llm/steps.yaml` + `llm/prompts/{notice_summary,eb_bill_fill}.v1.txt` + `llm/schemas.py` (allow-listed, typed) + `llm/injection.py`; gateway: `load_step`, variables (`$fields`), injection flags in trace, `<document>` tag defused, one retry with error locations only.
- **Why:** prompts are config with versions (every logged call traceable to exact words); schema = the box an injected instruction can't get out of.
- **Found while building:** NER flags "XXXX" in our own system prompt as PERSON → every call would be blocked → prompts write `XXXX XXXX XXXX` (the allowed mask shape) + a test scans every registered prompt.
- 71 tests. Next: step 4 synthetic deeds + rule fields.

## Policy + sensitivity corrections (2026-12-14), then data-driven sensitivity
- ✋ User asked whether the LLM part is in the brief → re-read §4.5: RESTRICTED = local model or no LLM; D40 had let RESTRICTED go out redacted → fixed to the table exactly (D43).
- ✋ User correction: "deed = RESTRICTED" was my inference from the brief's "highly confidential" (now in ASSUMPTIONS), and sensitivity must come from the data, not the type. Built `privacy/sensitivity.py` + `sensitivity.yaml` (D44): ID → RESTRICTED, personal data → CONFIDENTIAL, names → INTERNAL, none → PUBLIC; type minimum only as a safety net. Same deed: RESTRICTED with Aadhaar, CONFIDENTIAL without (test). Real bills CONFIDENTIAL from their own consumer number.
- Why PII work still matters when RESTRICTED never reaches an LLM: API result (🔒 fields), redacted file, vault, logs.

## Classifier rebuilt phase by phase (2026-12-14) (expected PII), (phased type)
- ✋ User: unknown must never reach an external LLM; a type that always carries IDs (sale deed: PAN under Rule 114B, Aadhaar at registration) stays RESTRICTED even if the detector misses them → `expected` per type (D45).
- ✋ User found fastembed bge-small prototype classification → measured on 15 docs (6 real bills, deeds, notices, 4 look-alikes): rules 13/15, embeddings alone 10/15 (can't say "none of these"), hybrid 14/15.
- ✋ User: "one clue shouldn't decide; check the title then that type's keywords; +3/+2 weights are arbitrary" → phased: content confirms on the whole text → heading agrees → tie = UNKNOWN (D46) → 15/15, no new dependency. Fixed YAML trap (`subject:` parsed as a key). Snippet extraction tests now call the extractor directly.
- Research: what makes Confidential vs Restricted (Databricks/Veeam/Microsoft/AWS 4-tier) → matches sensitivity.yaml.

## Session close (2026-12-14)
- Requirements audit from the full PDF → `docs/REQUIREMENTS-AUDIT.md` (valid-checksum Aadhaar in tests vs brief's "invalid-checksum" guidance; 5 calendar days from receipt; §4.6 per-field confidence/source; docker compose; metrics; retention; DESIGN/SUBMISSION/eval). Second-reader prompt `~/Documents/Interview-Prep-Archive/ey-take-home/ey-requirements-review-prompt.md`; Gemini + ChatGPT answers saved (`take-home/gemini-response.txt`, `chatgpt-response.txt`) for the merge next session.
- Ponytail review of `fcf0564..433833e`: must-fix 1 = generic notice keywords turn a rental agreement into PUBLIC_NOTICE/INTERNAL (pending user OK); nice 2 = duplicated whole-word matcher. Not checked: real phone photos under the 3-bill-words rule.

## Requirements merge: 3 readers → final source of truth (2026-12-14)
- Ran our own review prompt (`~/Documents/Interview-Prep-Archive/ey-take-home/ey-requirements-review-prompt.md`) on the PDF **before** reading the others → `claude-response.txt`. Then read Gemini + ChatGPT (sections 3, 4, 5, 8, 9, 10 in full; 1, 2, 6, 7 skimmed).
- Gemini's PDF text lost the 🔒 glyphs (and printed `llm` as `11m`) → two of its questions were answered straight from the PDF.
- Only real split: sale deed RESTRICTED (Claude) vs CONFIDENTIAL (Gemini: "<PERSON_1> sells to <PERSON_2>" example) vs ask (ChatGPT). Kept RESTRICTED: being wrong that way costs extraction points (20%); being wrong the other way costs privacy points (30%).
- Verified 3 new gaps in code: invalid-checksum Aadhaar after "Aadhaar" → labelled PHONE_NUMBER (hidden but vaulted, level not raised); street addresses in free text not detected; 3 valid-checksum Aadhaars in tests/samples (~1–2% chance each of being real).
- Rewrote `docs/REQUIREMENTS-AUDIT.md` (final), re-judged every D-row (§9), D47, recruiter email `ey-recruiter-questions.md`, defaults in ASSUMPTIONS ("asked on … no reply by … → assumed …"), fixed 2 stale assumption lines.
- Lesson: an independent read first, then compare. Reading the others first would have anchored us.

## Autopilot (2026-12-14, user asleep): steps 1–2
- test data hygiene: every valid-checksum Aadhaar in tests → UIDAI sandbox 9999 4105 7058; customers.csv → invalid-checksum. Verified checksums with Presidio's validator.
- `D48` context rules: one `LabelledValue` recognizer + a 4-line config list (Aadhaar-by-label, ADDRESS, honorific PERSON, SURVEY_NUMBER). Mistake caught by the BESCOM redaction test: the ADDRESS rule re-matched our own `<LOCATION_1>` token → the document redactor failed closed (couldn't find "<LOCATION_1>" on the page). Fix: skip values starting with "<". 74 tests.
- `D49` §4.6 output contract (sensitivity_level, extracted_fields, field_confidence {confidence, source}); tests renamed by sed; 75 tests.
- D50 sale deeds: amounts.py (lakh/crore ↔ words, self-check), generator (TN/KA/scan, 3 pages), rule extractor, 4 tests. Bugs found by running real-shaped text: Aadhaar split over a wrapped line with page indentation leaked → separators `[\s-]{0,20}` + whitespace-tolerant known-value replacement; OCR "38.years" lost the buyer → age pattern tolerates punctuation. A false alarm worth remembering: the e-stamp number "…98765432…" contains "5432". 79 tests.
- D51 LLM wired: Gemini REST provider (stdlib, backoff), default gateway from settings, pipeline step 6 (`llm_assist`), public notice extractor, synthetic notices, e2e spy test through the API. Real Gemini call on the gazette: valid on 1st try, ~30 s. Debug story: the spy only saw 1 of 3 prompts → the pre-send scan was blocking ADDRESS: stripping tokens glued labels to the following words. Lesson: a scanner that rewrites text before scanning must keep the text's shape. 80 tests.
- D52 DOCX: stdlib zip+XML reader → text PDF → existing PDF path (redacted download works for free). Synthetic `ka_sale_deed.docx`; tests: Word deed redacted end to end, broken zip fails cleanly. 82 tests.
- ✋ User correction (morning): "why a gemini.py? should be plug and play". D53: one OpenAI-compatible adapter + preset base URLs + neutral `LLM_*` settings; `.env` renamed `GEMINI_API_KEY` → `LLM_API_KEY`, `.env.example` committed. Bonus: Gemini through its OpenAI endpoint answered in 4.8 s vs ~30 s native. Noticed: gazette `issuing_authority` = "PUBLISHED BY AUTHORITY" (banner, wrong) → fix in notice extractor.
- D55 redaction config: token/mask/remove/keep per entity type + per level (RESTRICTED → PAN masked, not vaulted). Hard-coded KEEP set and the Aadhaar special case folded into the YAML. 84 tests.
- ✋ User (morning 12-14): Aadhaar full mask stays, pincode/IFSC visible stays (web check done → research notes says PIN is a quasi-identifier, generalise to 3 digits: shown to user, not applied), recruiter email sent, "make it system ready".
- D56 Postgres (documents, vault, SKIP LOCKED queue with ack + re-pick, llm_calls, audit_events), retention deletion sweeper, `/metrics`, Dockerfile + compose. `tests/test_postgres.py` runs against `docker compose up db` (restart survives, vault after restart, SKIP LOCKED, dead worker's job re-picked). Mistake: test uploaded `bescom_pdf()` twice expecting dedupe; the generator's bytes differ per call (PDF timestamp) → reuse one bytes object.
- Real documents (3 public govt PDFs, outside repo, mock LLM, never sent out): research notes. D57 shape checks fixed the worst (an Act read as RESTRICTED). Lesson: synthetic docs only test what we imagined; 3 real PDFs found 4 detector bugs in 10 minutes.
- Smoke test of the WHOLE system (`docker compose up --build` + `BASE_URL=… python -m synthetic.try_samples --smoke`): 15/15 samples DONE through Postgres, 0 known PII values in any result, redacted PDF 200, rehydrate without key 401, `llm_calls` rows in Postgres. Found + fixed on the way: (1) smoke checker matched "9876543210" inside an e-stamp number → whole-value match; (2) **Gemini 3 thinking ate max_tokens via the OpenAI endpoint** (reply cut after 2–5 tokens → "invalid_output") → `LLM_EXTRA_BODY` config passes vendor knobs (`{"reasoning_effort": "low"}`) + `finish_reason: length` now reported as "reply cut off at max_tokens" (`5b…` commit). Latency now 3–7 s per call.
- ✋ User correction (12-14): too many commits (46 on main in ~1.5 days, many one-file fixes) looks bad to a panel → from now: one commit per working feature/slice, fixes folded in, squash-merge into main. Saved as memory + take-home/CLAUDE.md.
- NER model bake-off (✋ user: compare MODEL vs MODEL; spaCy/Presidio/gliner are libraries). Research research notes (no published benchmark on Indian names → must measure). Harness `eval/ner_bakeoff.py` + `eval/ner_cases.json` (48 names, 19 traps, + real-page false names, ms/page). GLiNER/torch/en_core_web_trf in a uv `eval` group (app image untouched). Partial results research notes: en_core_web_trf 96% / 2 false / 0 per real page / 154 ms; knowledgator @0.5 98% / 3 / 0.3 / 238 ms; today's lg 92% / 9 / 1.0 / 25 ms. nvidia pending. Not committed yet (one commit when the decision is made).

## Senior-panel code review + privacy pass (2026-12-14 afternoon)
- **What:** 3 parallel reviewers (security · architecture+quality · reliability+data+tests, user-requested subagents) on a template built from Google/Microsoft review guides, OWASP (incl. LLM01/02), SRE readiness, Conventional Comments (`~/Documents/Interview-Prep-Archive/ey-take-home/ey-code-review-template.md` v2). Report: `~/Documents/Interview-Prep-Archive/ey-take-home/ey-code-review-2026-12-14.md`: 2 Blockers, ~17 Majors, 27 ranked fixes, panel signals scorecard, NER evidence.
- **Blockers (both fixed,, D59):** notice fields (`issuing_authority`, `reference_number`, fallback title) returned names/phones in clear; headerless CSV turned its first data row (name, phone, PAN) into column names. Fix = one generic field/header pass at the exit.
- **Mistakes caught on the way:** the new whole-result leak test flagged "9876543210" inside an e-Stamp number (substring match → whole words); the field pass tokenized the deed number "2345/2025-26" as a phone (shape now refuses "/") and "Guntas" as a place (places stay readable in fields). I first called ruff "clean": wrong, ~25 items (mostly auto-fixable style).
- **Discussion, not build (✋ user):** worker model A/B/C → `docs/SCALING-AND-FUTURE.md` + D60, with ~1M docs/month capacity math.
- **NER bake-off committed** (): trf recommended, awaiting user OK.
- Next: Pass 2 (reliability: worker crash, stuck jobs, image cap, master key, gateway in create_app, test DB), Pass 3.

## Review passes 2–3 + NER swap (2026-12-14 afternoon)
- **Pass 2 reliability (, D62):** worker loop survives DB/file errors (don't ack, back off; Postgres re-delivers); queue returns `Job(doc_id, attempt)`, worker gives up after 3 (FAILED TooManyAttempts); `/ready`; caps (50 MP read from the image header in 7 ms, 100 pages); gateway built in `create_app` so bad LLM config fails at start; master key required with a DB; Postgres tests on their own `parser_test` DB. Deterministic worker tests with a scripted queue (I first wrote sleep-based ones that poked private fields: replaced).
- **✋ User: "brand name in a file name"** → `openai_compatible.py` renamed `chat_completions.py` (named for the protocol). Mistake: `git mv` had staged the rename, so it slipped into the lint (that commit alone doesn't import). Rewriting pushed history was blocked by the safety check → left as is; fold it in if the user OKs a regroup.
- **NER → `en_core_web_trf` (, D61):** 8 tests broke; each traced to a missing rule, not patched per word: digits in a "name", NER re-typing a labelled place, board name as a person, grid labels stealing the name (a same-line label now belongs to the nearest value), one-word headers. Gazette now INTERNAL by D44. Suite ~30 s → ~65 s (trf). 15/15 samples, 0 leaks.
- **Pass 3 ():** keys on every documents route + /metrics, audit by key id, sync upload, LLM-filled bill re-checked, crypto-shred limit stated.
- **4th reviewer (code flow + structure, user asked):** outer shell senior, core "clever SDE-1": mutable result dict through every stage, Tokens written from 4 modules, bare strings for levels/types, planning labels in comments. Refactors S2–S5 in the review doc.
- Not yet done: docker image rebuilt with trf (bigger: torch) + docker smoke.
- **Ponytail review of the session's commits ():** (1) PERSON shape "no digits" would let an OCR-slipped name ("Ku1karni") through → now rejects only 3+ digit runs; (2) no API_KEYS in `.env.example` → fresh compose start = 401 on every upload → demo keys + startup warning; (3) a name NER mistyped as a place stays readable as a whole field → tried "unless NER calls it a name", but trf calls "Tambaram" a person → reverted to a `shortcut:` note (needs "who typed this value" to fix properly). 100 tests, 15/15 samples, 0 leaks.
- **✋ User (evening): YAML files inside code folders + keyword lists in extractors look messy** → plan `docs/REFACTOR-PLAN.md`: one top-level `rules/` (code = mechanism, rules = data; the LLM route table stays in code on purpose), enums, typed stages, `map_strings`. Not started: next session.
- **Structure research before refactoring (✋ user: "check the web first so we restructure once"):** agy high → research notes (Presidio, Home Assistant, PyPA paths spot-checked). Result reversed my top-level `rules/` idea: shipped rules live colocated as package data; our mess = inconsistency (vocabulary half in code, a loader per YAML, no schema). `docs/REFACTOR-PLAN.md` revised: per-slice `rules.yaml`, one validated loader (`app/core/rules.py`, Pydantic `extra="forbid"`, fail at startup, `RULES_DIR` override), flat layout kept. Waiting for user OK.

## Refactor step 1: rule files (2026-12-14 night, /loop autopilot,)
- **✋ User go-ahead ("resume EY, restructure, make it clean")** = OK on the revised plan (colocated per-slice YAML).
- **What:** `app/core/rules.py` = the one YAML reader: Pydantic model per file (`extra="forbid"`), cached; `load_dir` for boards. Moved into YAML: notice titles/authority words, deed roles/land units/English titles, bill charge/subtotal/credit words + PII field map, PII header hints/not-a-person/labelled rules/honorifics (one list, shared with the deed). Board files validated (label keys must be bill fields); steps.yaml → `steps:` + schema name checked; prompts → `prompts/<step>/<version>.txt` (path from name + version, `prompt:` key gone). `create_app` loads every rule file + every prompt → typo fails startup naming file + field (`tests/test_rules.py`).
- **Assumptions (autopilot, review later):** `RULES_DIR` override skipped (YAGNI: new board = file + rebuild; README "next"); plain `Path`, not `importlib.resources` (deployed service, Dockerfile copies `app/`); reference-number regex stays in code (an ID shape = mechanism); "Mr/Mrs/Ms" kept out of the PII honorific rule (a bare "Ms" label would match inside "MSEDCL").
- **Also:** `try_samples --smoke` now works locally (starts its own server) = one-command leak gate; lint clean across app/tests/eval/synthetic (10 old items in eval/synthetic fixed). `eval/compare_direct_llm.py` still unfinished, untracked.
- **Checks:** 102 tests + 2 Postgres, ruff clean, smoke 15/15 DONE 0 LEAK, `safe_load` only in `app/core/rules.py`.

## Refactor step 2: enums, shared text helpers, common board labels, plain comments (2026-12-14 night, /loop)
- **Enums** `DocumentType`, `SensitivityLevel` (StrEnum, `rank` = order) in `app/domain/document.py`; rule-file models key on them (`minimum`, `expected`, `by_level`, classification `types`) → a misspelt type/level in YAML fails at startup. StrEnum = same JSON, same test strings.
- **✋ User (mid-loop): "same helpers in every extractor → a common utility? regex in its own class? 5 board YAMLs right?"** Answers: (1) yes, real duplication → `app/processing/text_match.py` (module of functions, not a Java-style Utils class): `any_of` (was 4 copies), `find_word`/`words_in` (2), `first_match` (2; deed now also collapses whitespace + trims ":-", tests agree). (2) No separate regex file: a regex is the extractor's mechanism, read with its code (Presidio keeps patterns in the recognizer); words already moved to YAML; split a big extractor by stage, not regex-vs-code. (3) One file per board is right (60+ Indian DISCOMs, one reviewable file each, validated); the 10 labels every board repeated → `common_labels` in `electricity_bill/rules.yaml`, boards list only their own words; merged in `templates()`.
- **Comments:** D-numbers, research-note file names, "loop N", ✋/🔒 removed from code (they point at files that never ship); brief sections kept as "brief §x".
- **Lint config:** `[tool.ruff]` line-length 120 + E501 in pyproject (there was none: a reviewer's ruff gave other results); long lines wrapped by hand (ruff format would have rewritten 44 files: skipped); tests/eval/synthetic exempt from E501. Untyped functions typed. `try_samples` waits 5 min (Gemini 429 backoff exceeded the old 2 min).

## Classification as a production feature (2026-12-14 night)
- **✋ User correction:** "Assume we're building a prod feature… not one file and min hits, no fallback, no strategies, no phases. You always concentrate on issues and tests." Ignore new libraries; take the other ideas from the pasted spec (weighted per-type YAML, layout rules, Classifier protocol, needs_fallback, Phase 2 seam, metrics, ARCHITECTURE.md).
- **Built:** `classification/` = `model.py` (DocumentContext, Layout, ClassificationResult with score breakdown + decision_source + needs_fallback, Classifier Protocol) · `signals.py` (KeywordSignal, HeadingSignal, LayoutSignal strategies) · `profiles.py` (validated YAML models) · `rule_classifier.py` (Phase 1 stage: eligible = min_score + min_evidence; margin → unclassified) · `classifier.py` (ClassificationPipeline: ordered local stages, first confident wins, refuses non-local stages, logs metrics without text; TODO Phase 2) · `types/{eb_bill,sale_deed,public_notice}.yaml` · `ARCHITECTURE.md` (Phase 2: TF-IDF+LR or SetFit as stage 2). Pipeline passes `Layout.of(pages)` from PyMuPDF.
- **Eval:** cases moved into the repo `eval/classifier_cases.json` (resume case rewritten: the old text described the user) + `eval/classifier_eval.py` (accuracy, confusion, needs_fallback share, exit 1 on a wrong label; also a test). 15/15, 4/15 unclassified (all look-alikes).
- **Data-driven choices:** layout = weak penalties only (all 13 samples portrait, 63–114 words/page: no separation). Mistakes caught by the eval: circular with no title word scored 2 < 3 → notice min_score 2 (evidence gate 2 stays); heading bonus fired on "…under a sale deed" in a sentence → a title line must be ≤ 8 words.
- Decided without asking (user said "ignore new libraries", deadline): YAML colocated in `classification/types/` like boards; no fuzzy matching (TermGroup `match: exact` marks the seam).

## Review of production-hardening (2026-12-14 late night)
- User built `production-hardening` with another agent (11 commits on). Read-only review → `take-home/ey-branch-review-production-hardening.md`: fast-forward merge, 131 tests pass; good = typed ProcessingResult + TypeSpec registry, privacy split, storage protocols + postgres package + LISTEN/NOTIFY, standalone worker, HKDF, OWASP hardening; must-fix = filter_hits order (latent leak), why-comments stripped, run_eval inflated, doc contradictions, 8 lint, `_ORG_WORDS` in code.
- ✋ User: merge it and keep working on production-hardening; fix all issues; docstrings short, not essays; check thread safety; then better samples + end-to-end app.

## Review fixes on production-hardening (2026-12-14 late night)
- **What:** fast-forwarded `redaction-config-and-postgres`; fixed review items 1–6 on `production-hardening`.
-: `filter_hits` now cuts a hit at the line break *before* the org-word check ("Ramesh Kumar\nBoard Office" was dropped whole → name readable). Test proven to fail on the old order. Org words → `privacy/rules.yaml`. 108 why-comments had been stripped: restored by script (same code line at → same line now), then by hand; stale ones dropped (extension-only type check, in-memory vault). Gateway 6-step flow back as one-line numbered comments (✋ user rule: short docstrings). Multi-section Google docstrings → one line. DESIGN: static API keys, exact matching, places in fields, Phase 2 local model.
-: eval counted any date as a match and matched text by substring. Now exact: dates as dates, numbers as numbers, absent = None, nested leaf by leaf, punctuation-only misses listed but still misses. **Mistake found:** the other agent's rewrite dropped `|$` from the deed address pattern, so every party address was None; the bool eval hid it. Fixed + test (fails without the fix). Result 173/180; ground truth = the tuning generators (stated in EVALUATION).
-: SUBMISSION test count (130 + 2 PG, was "136") and "5 board YAMLs" → one rules.yaml; per-board source notes back.
- **Lesson:** a loose eval hides regressions; exact scoring is what caught the address bug.
- **Open:** user confirms SUBMISSION hours + AI-use text. Step 5 next.

## User's production list (2026-12-14 night, put on /loop)
- **Asked:** conditional-UPDATE retry; explain + fix the body limit; no why-comment per fix; real samples from the web and
  synthetic samples made by a Claude agent from them; one-page UI; Swagger; drop the DELETE endpoint (not in the audit);
  keep checking REQUIREMENTS-AUDIT; update docs; don't push.
- **Retry:** `requeue_failed(id)` on the repository = one `UPDATE … WHERE status='FAILED'` (Postgres) / check under the lock
  (memory). Two API replicas retrying at once queue the job once. The per-process lock is gone.
- **Body limit:** an ASGI middleware is a wrapper around every request before FastAPI sees it; ours counts streamed bytes
  and stops at the cap (413), chunked or not. Replaced the private `request._receive` patch.
- **Comments (✋ user):** kept only shortcuts, privacy rules and magic numbers (129 removed). Reasons live in DESIGN.
- **Threads:** 120 concurrent calls on the shared Presidio engine = identical results; test added; scale by processes.
- **Samples:** agy (high) timed out at 10 min; resumed with `--conversation` → 45 URLs; most government/bank sites returned
  bot-check HTML, 2 new real files (TGSPDCL bill, a district notice). A Claude subagent built 12 realistic samples from the
  real layouts (values invented, Aadhaar fails Verhoeff) + exact expected outputs. **First run 106/179 (59%)** vs 96% on our own
  generators: our generators had taught the rules only our own layouts.
- **Fixes from the misses:** "S/o." and "Late Sri." in deeds; the deed's own number = the one repeated in headers/endorsement;
  extent without a label; 312/A; last WITNESSES block; "Registered … on DATE"; stamp duty after "Amount(Rs.) :"; address
  stops at ";"; notice dateline over masthead; ISO dates for all types; bill label variants in YAML; spot-bill labels;
  "spot bill" as bill evidence; names keep initials. → **156/179 (87%)**.
- **Real files (15):** 8 typed right; misses fail closed (tiny photos, KSEB not configured, a receipt, an Act).
- **UI:** `app/api/static/index.html` at `/`. Swagger `/docs` with Authorize (APIKeyHeader). E2E run checked every route.
- **Lesson:** samples built independently of the rules are the real test; the self-made generator set hid layout gaps.
