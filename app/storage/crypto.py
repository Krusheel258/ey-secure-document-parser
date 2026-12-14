"""Cryptographic primitives for HKDF subkey derivation and AES-256-GCM sealing."""

import os

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

NONCE_BYTES = 12  # the GCM standard; a fresh random nonce per encryption


def generate_key() -> bytes:
    """Generate a fresh 256-bit AES-GCM key."""
    return AESGCM.generate_key(bit_length=256)


def derive_subkey(master_key: bytes, purpose: str) -> bytes:
    """Derive a 32-byte domain-separated subkey from ``master_key`` via HKDF-SHA256."""
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=f"ey-parser:{purpose}:v1".encode(),
    ).derive(master_key)


def seal(aead: AESGCM, data: bytes, associated_data: str) -> bytes:
    """Encrypt ``data`` with AES-GCM and prepend a fresh 96-bit nonce."""
    nonce = os.urandom(NONCE_BYTES)
    return nonce + aead.encrypt(nonce, data, associated_data.encode())


def unseal(aead: AESGCM, blob: bytes, associated_data: str) -> bytes:
    """Authenticate and decrypt a payload produced by :func:`seal`."""
    return aead.decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], associated_data.encode())
