"""Vault: token → original value per document, encrypted, so a redacted result can be rehydrated.

Envelope encryption (AES-256-GCM): each document gets its own random data key; the data key is stored only
wrapped (encrypted) by a vault subkey derived via HKDF from VAULT_MASTER_KEY. Keys and ciphertexts live in
separate stores: deleting a document drops just its key, and any ciphertext left behind is unreadable
(crypto-shredding).
Limit: on Postgres the keys and ciphertexts share one database, so its backups hold both; real crypto-shredding
needs the keys in a separate store (a KMS) with its own backup policy.
The document id is bound in as associated data, so one document's entry can't be swapped in for another's."""

import json
import os
from datetime import UTC, datetime, timedelta
from threading import Lock
from typing import Protocol

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

NONCE_BYTES = 12  # the GCM standard; a fresh random nonce per encryption


def derive_subkey(master_key: bytes, purpose: str) -> bytes:
    """Derive a 32-byte domain-separated subkey from the master key via HKDF-SHA256."""
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=f"ey-parser:{purpose}:v1".encode(),
    ).derive(master_key)


class Vault(Protocol):
    def put(self, doc_id: str, originals: dict[str, str]) -> None: ...

    def get(self, doc_id: str) -> dict[str, str] | None:
        """None when never stored, expired or deleted."""
        ...

    def delete(self, doc_id: str) -> None: ...

    def purge_expired(self, now: datetime | None = None) -> int: ...


class InMemoryVault:
    def __init__(self, master_key: bytes, retention: timedelta) -> None:
        self._master = AESGCM(master_key)
        self._retention = retention
        self._keys: dict[str, tuple[bytes, datetime]] = {}  # doc id → (wrapped data key, expires_at)
        self._ciphertexts: dict[str, bytes] = {}
        self._lock = Lock()

    def put(self, doc_id: str, originals: dict[str, str]) -> None:
        data_key = AESGCM.generate_key(bit_length=256)
        ciphertext = seal(AESGCM(data_key), json.dumps(originals).encode(), doc_id)
        wrapped = seal(self._master, data_key, doc_id)
        with self._lock:
            self._ciphertexts[doc_id] = ciphertext
            self._keys[doc_id] = (wrapped, datetime.now(UTC) + self._retention)

    def get(self, doc_id: str) -> dict[str, str] | None:
        with self._lock:
            wrapped, expires_at = self._keys.get(doc_id, (None, None))
            if wrapped is None or expires_at <= datetime.now(UTC):
                self._keys.pop(doc_id, None)
                return None
            ciphertext = self._ciphertexts[doc_id]
        data_key = unseal(self._master, wrapped, doc_id)
        return json.loads(unseal(AESGCM(data_key), ciphertext, doc_id))

    def delete(self, doc_id: str) -> None:
        with self._lock:
            self._keys.pop(doc_id, None)  # the key is what matters; the ciphertext is now noise

    def purge_expired(self, now: datetime | None = None) -> int:
        cutoff = now or datetime.now(UTC)
        with self._lock:
            expired = [doc_id for doc_id, (_, exp) in self._keys.items() if exp <= cutoff]
            for doc_id in expired:
                self._keys.pop(doc_id, None)
                self._ciphertexts.pop(doc_id, None)
            return len(expired)


def seal(aead: AESGCM, data: bytes, doc_id: str) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return nonce + aead.encrypt(nonce, data, doc_id.encode())


def unseal(aead: AESGCM, blob: bytes, doc_id: str) -> bytes:
    return aead.decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], doc_id.encode())
