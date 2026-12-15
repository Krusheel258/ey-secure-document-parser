-- Idempotent PostgreSQL schema for documents, envelope vault, durable jobs, LLM logs, and audit trail.

CREATE TABLE IF NOT EXISTS documents (
    id          TEXT PRIMARY KEY,
    file_type   TEXT NOT NULL,
    sha256      TEXT NOT NULL UNIQUE,
    size_bytes  BIGINT NOT NULL,
    status      TEXT NOT NULL,
    result      JSONB,
    error       TEXT,
    created_at  TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS documents_created_at ON documents (created_at);
CREATE INDEX IF NOT EXISTS documents_status ON documents (status);

-- Separate key and ciphertext tables so dropping keys cryptographically shreds stored mappings.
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

CREATE TABLE IF NOT EXISTS jobs (
    doc_id       TEXT PRIMARY KEY,
    enqueued_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    claimed_at   TIMESTAMPTZ,
    attempts     INT NOT NULL DEFAULT 0
);
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS available_at TIMESTAMPTZ NOT NULL DEFAULT now();
CREATE INDEX IF NOT EXISTS jobs_pending ON jobs (available_at, enqueued_at, claimed_at);

CREATE TABLE IF NOT EXISTS llm_calls (
    id            BIGSERIAL PRIMARY KEY,
    doc_id        TEXT NOT NULL,
    at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    step          TEXT NOT NULL,
    version       TEXT,
    provider      TEXT,
    model         TEXT,
    sensitivity   TEXT,
    route         TEXT,
    outcome       TEXT NOT NULL,
    prompt_sha256 TEXT,
    input_tokens  INT,
    output_tokens INT,
    latency_ms    INT
);
-- the full call trace (spans, errors, findings); added later, so existing databases get it too
ALTER TABLE llm_calls ADD COLUMN IF NOT EXISTS trace JSONB;
CREATE INDEX IF NOT EXISTS llm_calls_doc_id ON llm_calls (doc_id);

CREATE TABLE IF NOT EXISTS audit_events (
    id      BIGSERIAL PRIMARY KEY,
    at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    event   TEXT NOT NULL,
    doc_id  TEXT,
    actor   TEXT
);
CREATE INDEX IF NOT EXISTS audit_events_doc_id ON audit_events (doc_id);
