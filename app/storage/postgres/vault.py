"""PostgreSQL envelope-encrypted ``Vault`` separating keys and ciphertexts."""

import json
from datetime import UTC, datetime, timedelta

from psycopg_pool import ConnectionPool

from app.storage.crypto import AESGCM, generate_key, seal, unseal


class PostgresVault:
    """Postgres-backed envelope-encrypted ``Vault`` separating keys and ciphertexts."""

    def __init__(self, pool: ConnectionPool, master_key: bytes, retention: timedelta) -> None:
        """Bind the vault to ``pool`` with a derived AES-256 key and retention TTL."""
        self._pool, self._master, self._retention = pool, AESGCM(master_key), retention

    def put(self, doc_id: str, originals: dict[str, str]) -> None:
        """Encrypt token mappings with a fresh DEK and store wrapped key and ciphertext."""
        data_key = generate_key()
        blob = seal(AESGCM(data_key), json.dumps(originals).encode(), doc_id)
        wrapped = seal(self._master, data_key, doc_id)
        with self._pool.connection() as conn, conn.transaction():
            conn.execute(
                "INSERT INTO vault_ciphertexts VALUES (%s, %s) ON CONFLICT (doc_id) DO UPDATE"
                " SET ciphertext = EXCLUDED.ciphertext",
                (doc_id, blob),
            )
            conn.execute(
                "INSERT INTO vault_keys VALUES (%s, %s, %s) ON CONFLICT (doc_id) DO UPDATE"
                " SET wrapped_key = EXCLUDED.wrapped_key, expires_at = EXCLUDED.expires_at",
                (doc_id, wrapped, datetime.now(UTC) + self._retention),
            )

    def get(self, doc_id: str) -> dict[str, str] | None:
        """Fetch and decrypt token mappings, deleting and returning ``None`` if expired."""
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT k.wrapped_key, k.expires_at, c.ciphertext FROM vault_keys k"
                " JOIN vault_ciphertexts c USING (doc_id) WHERE doc_id = %s",
                (doc_id,),
            ).fetchone()
        if row is None or row["expires_at"] <= datetime.now(UTC):
            self.delete(doc_id)  # retention over: shred on first read after expiry
            return None
        data_key = unseal(self._master, row["wrapped_key"], doc_id)
        return json.loads(unseal(AESGCM(data_key), row["ciphertext"], doc_id))

    def delete(self, doc_id: str) -> None:
        """Delete wrapped key and ciphertext rows for ``doc_id``."""
        with self._pool.connection() as conn, conn.transaction():
            conn.execute("DELETE FROM vault_keys WHERE doc_id = %s", (doc_id,))  # the key is what matters
            conn.execute("DELETE FROM vault_ciphertexts WHERE doc_id = %s", (doc_id,))

    def purge_expired(self, now: datetime | None = None) -> int:
        """Delete expired vault keys and their associated ciphertexts."""
        cutoff = now or datetime.now(UTC)
        with self._pool.connection() as conn, conn.transaction():
            rows = conn.execute("DELETE FROM vault_keys WHERE expires_at <= %s RETURNING doc_id", (cutoff,)).fetchall()
            if rows:
                ids = [r["doc_id"] for r in rows]
                conn.execute("DELETE FROM vault_ciphertexts WHERE doc_id = ANY(%s)", (ids,))
            return len(rows)
