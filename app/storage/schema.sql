-- Applied at startup (idempotent). One database for every store: records, vault, queue, LLM call log.

CREATE TABLE IF NOT EXISTS documents (
    id          TEXT PRIMARY KEY,
    file_type   TEXT NOT NULL,                 -- the filename is never kept: it can hold PII
    sha256      TEXT NOT NULL UNIQUE,          -- same bytes = same document (idempotent upload)
    size_bytes  BIGINT NOT NULL,
    status      TEXT NOT NULL,
    result      JSONB,                         -- redacted only: tokens, never originals
    error       TEXT,                          -- error type only, never a message
    created_at  TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS documents_created_at ON documents (created_at);
CREATE INDEX IF NOT EXISTS documents_status ON documents (status);

-- Vault: wrapped data keys and ciphertexts apart, so dropping a key shreds the ciphertext (and any backup of it)
CREATE TABLE IF NOT EXISTS vault_keys (
    doc_id      TEXT PRIMARY KEY,
    wrapped_key BYTEA NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS vault_keys_expires_at ON vault_keys (expires_at);
CREATE TABLE IF NOT EXISTS vault_ciphertexts (
    doc_id      TEXT PRIMARY KEY,
    ciphertext  BYTEA NOT NULL
);

-- Job queue: a worker claims a row with FOR UPDATE SKIP LOCKED; a claim older than the visibility timeout
-- (worker died mid-document) is picked up again, up to max attempts; the row is deleted when done.
CREATE TABLE IF NOT EXISTS jobs (
    doc_id      TEXT PRIMARY KEY,
    enqueued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    claimed_at  TIMESTAMPTZ,
    attempts    INT NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS jobs_pending ON jobs (enqueued_at, claimed_at);

-- One row per LLM call: what went where and what came back, never the text (prompt as SHA-256 only)
CREATE TABLE IF NOT EXISTS llm_calls (
    id            BIGSERIAL PRIMARY KEY,
    doc_id        TEXT NOT NULL,
    at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    step          TEXT NOT NULL,
    version       TEXT,
    provider      TEXT,
    model         TEXT,
    sensitivity   TEXT,
    route         TEXT,                        -- raw / redacted / none (policy)
    outcome       TEXT NOT NULL,               -- ok / blocked_by_policy / blocked_presend_scan / provider_error / invalid_output
    prompt_sha256 TEXT,
    input_tokens  INT,
    output_tokens INT,
    latency_ms    INT
);
CREATE INDEX IF NOT EXISTS llm_calls_doc_id ON llm_calls (doc_id);

-- Who saw raw PII (rehydration) and other security events: ids and roles, never values
CREATE TABLE IF NOT EXISTS audit_events (
    id      BIGSERIAL PRIMARY KEY,
    at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    event   TEXT NOT NULL,
    doc_id  TEXT,
    actor   TEXT
);
CREATE INDEX IF NOT EXISTS audit_events_doc_id ON audit_events (doc_id);
