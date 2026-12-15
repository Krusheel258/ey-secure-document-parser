"""PostgreSQL connection pool initialization and DDL bootstrap."""

from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA = Path(__file__).with_name("schema.sql")


def connect(url: str) -> ConnectionPool:
    """Open a pooled Postgres connection and apply idempotent DDL initialization."""
    pool = ConnectionPool(url, min_size=1, max_size=8, kwargs={"row_factory": dict_row}, open=True)
    with pool.connection() as conn:
        # one process at a time: CREATE IF NOT EXISTS still fails when several workers start on an empty database
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('ey-parser-schema'))")
        # shortcut: idempotent CREATE IF NOT EXISTS, no migration tool; Alembic once a column changes
        conn.execute(SCHEMA.read_text())
    return pool
