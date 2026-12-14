"""Live check in one command: start the real server, upload every file in synthetic/samples/, show the redacted
result and the rehydrated one, stop the server.

    uv run python -m synthetic.try_samples            # all samples
    uv run python -m synthetic.try_samples bescom     # only files whose name contains "bescom"
    uv run python -m synthetic.try_samples --smoke    # one line per file, fails if a known synthetic PII value
                                                      # is in any result
    BASE_URL=http://localhost:8000 REHYDRATE_KEY=… uv run python -m synthetic.try_samples --smoke
                                                      # the same, against a running stack (docker compose up)
"""

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

SAMPLES = Path(__file__).parent / "samples"
PORT = 8799
BASE = os.environ.get("BASE_URL") or f"http://127.0.0.1:{PORT}"
KEY = os.environ.get("REHYDRATE_KEY") or "try-rehydrator"  # a throwaway key for a local run
# values from the synthetic generators that must never appear in a redacted result
KNOWN_PII = ["Ramesh", "Venkatesan", "Gandhi Street", "Lakshmi", "Murugan", "Senthil", "Manjunath", "Savitha",
             "Arjun", "AMQPG4321H", "ABCPK1234F", "9999 4105 7058", "Mahesh Rao", "Govind Rao", "9876543210"]


def call(path: str, data: bytes | None = None, headers: dict | None = None) -> dict:
    req = urllib.request.Request(BASE + path, data=data, headers={"X-API-Key": KEY, **(headers or {})})
    with urllib.request.urlopen(req, timeout=10) as res:
        return json.load(res)


def upload(file: Path) -> str:
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{file.name}\"\r\n\r\n").encode() \
        + file.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    return call("/documents", body, {"Content-Type": f"multipart/form-data; boundary={boundary}"})["document_id"]


def wait(doc_id: str) -> dict:
    deadline = time.time() + 300  # a live LLM backing off a rate limit can take minutes
    while time.time() < deadline:
        doc = call(f"/documents/{doc_id}")
        if doc["status"] in ("DONE", "FAILED"):
            return doc
        time.sleep(0.2)
    raise TimeoutError(doc_id)


def smoke(files: list[Path]) -> None:
    leaks = 0
    for file in files:
        start = time.time()
        doc = wait(upload(file))
        r = doc["result"] or {}
        llm = next((s for s in r.get("processing_trace", []) if s.get("stage") == "llm"), {})
        text = json.dumps(r, ensure_ascii=False)  # whole values only: "9876543210" sits inside an e-stamp number
        found = [v for v in KNOWN_PII if re.search(rf"(?<!\w){re.escape(v)}(?!\w)", text)]
        leaks += len(found)
        print(f"{file.name:32} {doc['status']:6} {r.get('document_type', '-'):15} {r.get('sensitivity_level', '-'):12}"
              f" llm={llm.get('outcome', '-'):20} {time.time() - start:5.1f}s" + (f"  LEAK {found}" if found else ""))
    print(json.dumps(call("/metrics")))
    if leaks:
        sys.exit(f"{leaks} known PII value(s) in redacted results")


def main() -> None:
    args = [a for a in sys.argv[1:] if a != "--smoke"]
    files = [f for f in sorted(SAMPLES.iterdir()) if not args or args[0] in f.name]
    if os.environ.get("BASE_URL"):  # a running stack: only the smoke check makes sense
        return smoke(files)
    env = {**os.environ, "API_KEYS": json.dumps({KEY: "rehydrator"}), "STORAGE_DIR": tempfile.mkdtemp(),
           "VAULT_MASTER_KEY": base64.b64encode(os.urandom(32)).decode()}
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory", "--port", str(PORT)],
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):  # spaCy loads on first use, the server itself starts in about a second
            try:
                call("/health")
                break
            except OSError:
                time.sleep(0.2)
        if "--smoke" in sys.argv:
            return smoke(files)
        for file in files:
            doc = wait(upload(file))
            print(f"\n=== {file.name}: {doc['status']} {doc['error'] or ''}")
            print(json.dumps(doc["result"], indent=1, ensure_ascii=False))
            if doc["status"] == "DONE":
                back = call(f"/documents/{doc['document_id']}?rehydrate=true", headers={"X-API-Key": KEY})
                result = back["result"]
                shown = result.get("extracted_fields")
                print("--- rehydrated:", json.dumps(shown, ensure_ascii=False))
    finally:
        server.terminate()


if __name__ == "__main__":
    main()
