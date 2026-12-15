# What we checked before choosing

Real files were studied outside this repository, because the brief forbids real personal data. The samples here are synthetic
copies of those layouts.

| Question | What we found | What we did |
|---|---|---|
| **How do real bills look?** (BESCOM, TANGEDCO, MSEDCL, Adani, Tata Power, KSEB specimens) | Labels often sit above values in a grid. Extra charges mean fixed + energy + tax is not the total | Find the value first, then its label on the same line or above. Include other charges in the total check |
| **How do deeds differ by state?** | Same order everywhere: parties, price, property, witnesses. Units and words differ (cents, guntas, Vendee, Kraya Patra) | One extractor with word lists in YAML, and our own lakh/crore parser |
| **Are public notices always public?** | Not a change-of-name or title notice: they name private people | Words that mark a private person raise the level |
| **What makes a deed restricted?** | Deeds quote PAN (Income Tax Rule 114B) and often Aadhaar | A deed is `RESTRICTED` even if neither was found |
| **Show the last 4 Aadhaar digits?** | Allowed by RBI's KYC rules, but nothing requires it | Hide all 12 and store none |
| **Are PIN code and IFSC personal?** | Not on their own. With other data, a PIN code narrows down a person | Keep both visible; a policy change is one line |
| **Which model finds Indian names best?** | See the comparison in [`EVALUATION.md`](EVALUATION.md#3-pii-detection) | spaCy `en_core_web_trf`: fewest false alarms |
| **Rules or embeddings for the type?** | On our first 15 cases: rules 13, embeddings 10, both together 14. Embeddings cannot say "none of these" | Rules first, with a place for a local model later |
| **How to redact a file properly?** | A black box leaves the text selectable. Presidio's image redactor and Dangerzone work on pixels | Delete PDF text, flatten scans, then read the output again |
| **Buy or build the LLM gateway?** | LiteLLM and instructor hide the privacy boundary; LLM Guard is archived | A small gateway we own, with one adapter for OpenAI-compatible APIs |
| **Regional OCR?** | Tesseract Kannada had about 8% character errors on one benchmark, Surya about 4% but slow (26 s a page) | English only for now; the plan is in [`DESIGN.md`](DESIGN.md#4-adding-to-it) |
| **False alarms on real government PDFs?** | "Government" read as a PAN, dates read as phone numbers | Check the real shape of a PAN and a phone number |
