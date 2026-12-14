"""Vault: token → original value per document, encrypted, so a redacted result can be rehydrated.

Envelope encryption (AES-256-GCM): each document gets its own random data key; the data key is stored only
wrapped (encrypted) by the master key from env VAULT_MASTER_KEY. Keys and ciphertexts live in separate stores:
deleting a document drops just its key, and any ciphertext left behind is unreadable (crypto-shredding).
Limit: on Postgres the keys and ciphertexts share one database, so its backups hold both; real crypto-shredding
needs the keys in a separate store (a KMS) with its own backup policy (see the production path in the docs).
The document id is bound in as associated data, so one document's entry can't be swapped in for another's."""

import json
import os
from datetime import UTC, datetime, timedelta
from typing import Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

NONCE_BYTES = 12  # the GCM standard; a fresh random nonce per encryption


class Vault(Protocol):
    def put(self, doc_id: str, originals: dict[str, str]) -> None: ...

    def get(self, doc_id: str) -> dict[str, str] | None:
        """None when never stored, expired or deleted."""
        ...

    def delete(self, doc_id: str) -> None: ...


class InMemoryVault:
    # shortcut: in memory, lost on restart; Postgres (two tables: keys, ciphertexts) in the ship loop
    def __init__(self, master_key: bytes, retention: timedelta) -> None:
        self._master = AESGCM(master_key)
        self._retention = retention
        self._keys: dict[str, tuple[bytes, datetime]] = {}  # doc id → (wrapped data key, expires_at)
        self._ciphertexts: dict[str, bytes] = {}

    def put(self, doc_id: str, originals: dict[str, str]) -> None:
        data_key = AESGCM.generate_key(bit_length=256)
        self._ciphertexts[doc_id] = seal(AESGCM(data_key), json.dumps(originals).encode(), doc_id)
        self._keys[doc_id] = (seal(self._master, data_key, doc_id), datetime.now(UTC) + self._retention)

    def get(self, doc_id: str) -> dict[str, str] | None:
        wrapped, expires_at = self._keys.get(doc_id, (None, None))
        if wrapped is None or expires_at <= datetime.now(UTC):
            self.delete(doc_id)  # retention over: shred on first read after expiry
            return None
        data_key = unseal(self._master, wrapped, doc_id)
        return json.loads(unseal(AESGCM(data_key), self._ciphertexts[doc_id], doc_id))

    def delete(self, doc_id: str) -> None:
        self._keys.pop(doc_id, None)  # the key is what matters; the ciphertext is now noise


def seal(aead: AESGCM, data: bytes, doc_id: str) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return nonce + aead.encrypt(nonce, data, doc_id.encode())


def unseal(aead: AESGCM, blob: bytes, doc_id: str) -> bytes:
    return aead.decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], doc_id.encode())
