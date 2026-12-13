"""Live check in one command: start the real server, upload every file in synthetic/samples/, show the redacted
result and the rehydrated one, stop the server.

    uv run python -m synthetic.try_samples            # all samples
    uv run python -m synthetic.try_samples bescom     # only files whose name contains "bescom"
"""

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

SAMPLES = Path(__file__).parent / "samples"
PORT = 8799
BASE = f"http://127.0.0.1:{PORT}"
KEY = "try-rehydrator"  # a throwaway key for this local run only


def call(path: str, data: bytes | None = None, headers: dict | None = None) -> dict:
    req = urllib.request.Request(BASE + path, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=10) as res:
        return json.load(res)


def upload(file: Path) -> str:
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{file.name}\"\r\n\r\n").encode() \
        + file.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    return call("/documents", body, {"Content-Type": f"multipart/form-data; boundary={boundary}"})["document_id"]


def wait(doc_id: str) -> dict:
    for _ in range(100):
        doc = call(f"/documents/{doc_id}")
        if doc["status"] in ("DONE", "FAILED"):
            return doc
        time.sleep(0.2)
    raise TimeoutError(doc_id)


def main() -> None:
    files = [f for f in sorted(SAMPLES.iterdir()) if not sys.argv[1:] or sys.argv[1] in f.name]
    env = {**os.environ, "API_KEYS": json.dumps({KEY: "rehydrator"}), "STORAGE_DIR": tempfile.mkdtemp(),
           "VAULT_MASTER_KEY": base64.b64encode(os.urandom(32)).decode()}
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT)],
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):  # spaCy loads on first use, the server itself starts in about a second
            try:
                call("/health")
                break
            except OSError:
                time.sleep(0.2)
        for file in files:
            doc = wait(upload(file))
            print(f"\n=== {file.name}: {doc['status']} {doc['error'] or ''}")
            print(json.dumps(doc["result"], indent=1, ensure_ascii=False))
            if doc["status"] == "DONE":
                back = call(f"/documents/{doc['document_id']}?rehydrate=true", headers={"X-API-Key": KEY})
                result = back["result"]
                shown = result.get("fields") or [t["records"] for t in result.get("tables", [])]
                print("--- rehydrated:", json.dumps(shown, ensure_ascii=False))
    finally:
        server.terminate()


if __name__ == "__main__":
    main()
