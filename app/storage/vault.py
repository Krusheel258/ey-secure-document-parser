"""Envelope-encrypted vault mapping redaction tokens back to original values."""

import json
import os
from datetime import UTC, datetime, timedelta
from threading import Lock
from typing import Protocol

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

NONCE_BYTES = 12  # Standard 96-bit AES-GCM nonce length.


def derive_subkey(master_key: bytes, purpose: str) -> bytes:
    """Derive a 32-byte domain-separated subkey from ``master_key`` via HKDF-SHA256."""
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=f"ey-parser:{purpose}:v1".encode(),
    ).derive(master_key)


class Vault(Protocol):
    """Encrypted token-to-original store supporting expiration and erasure."""

    def put(self, doc_id: str, originals: dict[str, str]) -> None:
        """Encrypt and store token mappings for ``doc_id``."""
        ...

    def get(self, doc_id: str) -> dict[str, str] | None:
        """Return decrypted token mappings, or ``None`` if absent or expired."""
        ...

    def delete(self, doc_id: str) -> None:
        """Delete key material and/or ciphertext for ``doc_id``."""
        ...

    def purge_expired(self, now: datetime | None = None) -> int:
        """Remove expired entries and return the count deleted."""
        ...


class InMemoryVault:
    """Thread-safe envelope-encrypted in-memory ``Vault`` for dev and tests."""

    def __init__(self, master_key: bytes, retention: timedelta) -> None:
        """Initialize the vault with an AES-256 master key and retention TTL."""
        self._master = AESGCM(master_key)
        self._retention = retention
        self._keys: dict[str, tuple[bytes, datetime]] = {}
        self._ciphertexts: dict[str, bytes] = {}
        self._lock = Lock()

    def put(self, doc_id: str, originals: dict[str, str]) -> None:
        """Encrypt ``originals`` with a fresh per-document DEK wrapped by ``master_key``."""
        data_key = AESGCM.generate_key(bit_length=256)
        ciphertext = seal(AESGCM(data_key), json.dumps(originals).encode(), doc_id)
        wrapped = seal(self._master, data_key, doc_id)
        with self._lock:
            self._ciphertexts[doc_id] = ciphertext
            self._keys[doc_id] = (wrapped, datetime.now(UTC) + self._retention)

    def get(self, doc_id: str) -> dict[str, str] | None:
        """Unwrap DEK and decrypt token mappings, returning ``None`` if expired."""
        with self._lock:
            wrapped, expires_at = self._keys.get(doc_id, (None, None))
            if wrapped is None or expires_at <= datetime.now(UTC):
                self._keys.pop(doc_id, None)
                return None
            ciphertext = self._ciphertexts[doc_id]
        data_key = unseal(self._master, wrapped, doc_id)
        return json.loads(unseal(AESGCM(data_key), ciphertext, doc_id))

    def delete(self, doc_id: str) -> None:
        """Drop the wrapped data key so remaining ciphertext is unrecoverable."""
        with self._lock:
            self._keys.pop(doc_id, None)

    def purge_expired(self, now: datetime | None = None) -> int:
        """Evict all entries whose expiration precedes ``now``."""
        cutoff = now or datetime.now(UTC)
        with self._lock:
            expired = [doc_id for doc_id, (_, exp) in self._keys.items() if exp <= cutoff]
            for doc_id in expired:
                self._keys.pop(doc_id, None)
                self._ciphertexts.pop(doc_id, None)
            return len(expired)


def seal(aead: AESGCM, data: bytes, doc_id: str) -> bytes:
    """Encrypt ``data`` with AES-GCM and prepend a fresh 96-bit nonce."""
    nonce = os.urandom(NONCE_BYTES)
    return nonce + aead.encrypt(nonce, data, doc_id.encode())


def unseal(aead: AESGCM, blob: bytes, doc_id: str) -> bytes:
    """Authenticate and decrypt a payload produced by ``seal``."""
    return aead.decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], doc_id.encode())
