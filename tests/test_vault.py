from datetime import timedelta

import pytest
from cryptography.exceptions import InvalidTag

from app.storage.crypto import AESGCM
from app.storage.memory import InMemoryVault

ORIGINALS = {"<PERSON_1>": "Priya Sharma", "<PHONE_NUMBER_1>": "9876543210"}


def make_vault(retention=timedelta(days=30)):
    return InMemoryVault(AESGCM.generate_key(bit_length=256), retention)


def test_round_trip_and_nothing_stored_in_clear():
    vault = make_vault()
    vault.put("doc-1", ORIGINALS)
    assert vault.get("doc-1") == ORIGINALS
    stored = repr(vault.__dict__).encode()
    assert b"Priya" not in stored and b"9876543210" not in stored


def test_delete_shreds_the_key_even_though_the_ciphertext_remains():
    vault = make_vault()
    vault.put("doc-1", ORIGINALS)
    vault.delete("doc-1")
    assert vault.get("doc-1") is None
    assert "doc-1" in vault._ciphertexts  # left behind like a backup copy would be, and unreadable without the key


def test_expired_entry_is_gone():
    vault = make_vault(retention=timedelta(seconds=-1))
    vault.put("doc-1", ORIGINALS)
    assert vault.get("doc-1") is None


def test_an_entry_cannot_be_read_as_another_document():
    vault = make_vault()
    vault.put("doc-1", ORIGINALS)
    vault.put("doc-2", {})
    vault._ciphertexts["doc-2"] = vault._ciphertexts["doc-1"]  # an attacker swaps rows in the store
    with pytest.raises(InvalidTag):
        vault.get("doc-2")
