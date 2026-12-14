import os
from pathlib import Path
from typing import Protocol

from app.storage.vault import AESGCM, seal, unseal


def redacted_key(doc_id: str) -> str:
    """Where a document's redacted copy is stored, next to its original."""
    return f"{doc_id}-redacted"


class FileStore(Protocol):
    """Where the original uploaded bytes live. Disk now; S3/Blob later behind the same three methods."""

    def put(self, key: str, content: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


class LocalFileStore:
    """One file per key: <root>/<key> (a document id, never the original filename: it can hold PII).
    Encrypted at rest with AES-256-GCM under the master key. "file:" + key is bound in as associated data, so one
    document's file copied over another's fails to decrypt instead of being served (the prefix keeps a file apart
    from a vault entry under the same id).
    shortcut: one master key for every file; per-document data keys (crypto-shred, like the vault) at the
    retention step."""

    def __init__(self, root: Path, master_key: bytes) -> None:
        self._root = root
        self._root.mkdir(parents=True, exist_ok=True)
        self._aead = AESGCM(master_key)

    def put(self, key: str, content: bytes) -> None:
        tmp = self._path(key).with_name(key + ".tmp")
        tmp.write_bytes(seal(self._aead, content, "file:" + key))
        os.replace(tmp, self._path(key))  # atomic rename: a reader never sees a half-written file

    def get(self, key: str) -> bytes:
        return unseal(self._aead, self._path(key).read_bytes(), "file:" + key)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def _path(self, key: str) -> Path:
        path = self._root / key
        if path.parent != self._root:  # a key like "../../etc/passwd" must not escape the folder
            raise ValueError("invalid storage key")
        return path
