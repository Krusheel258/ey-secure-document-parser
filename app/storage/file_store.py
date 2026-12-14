"""Encrypted local filesystem storage for raw uploads and redacted PDFs."""

import os
from pathlib import Path

from app.storage.crypto import AESGCM, seal, unseal


def redacted_key(doc_id: str) -> str:
    """Return the storage key for a document's redacted PDF copy."""
    return f"{doc_id}-redacted"


class LocalFileStore:
    """AES-256-GCM encrypted local disk store keyed by opaque document IDs.

    Original filenames are never used on disk to avoid leaking PII in paths.
    Each object binds ``file:<key>`` as AEAD associated data so ciphertexts cannot
    be swapped across keys or reused with vault records.
    """

    def __init__(self, root: Path, master_key: bytes) -> None:
        """Create the store under ``root`` using a 32-byte AES-256 key."""
        self._root = root
        self._root.mkdir(parents=True, exist_ok=True)
        self._aead = AESGCM(master_key)

    def put(self, key: str, content: bytes) -> None:
        """Encrypt and atomically write ``content`` under ``key``."""
        tmp = self._path(key).with_name(key + ".tmp")
        tmp.write_bytes(seal(self._aead, content, "file:" + key))
        os.replace(tmp, self._path(key))  # atomic rename: a reader never sees a half-written file

    def get(self, key: str) -> bytes:
        """Read, authenticate, and decrypt the object stored at ``key``."""
        return unseal(self._aead, self._path(key).read_bytes(), "file:" + key)

    def delete(self, key: str) -> None:
        """Unlink the object at ``key`` if it exists."""
        self._path(key).unlink(missing_ok=True)

    def _path(self, key: str) -> Path:
        path = self._root / key
        if path.parent != self._root:  # a key like "../../etc/passwd" must not escape the folder
            raise ValueError("invalid storage key")
        return path
