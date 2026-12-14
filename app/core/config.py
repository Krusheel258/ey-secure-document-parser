"""Application configuration loaded from environment variables and `.env`."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings populated from environment variables or a local `.env` file."""

    # .env at the project root, from any folder; extra="ignore": keys for later steps don't break startup
    model_config = SettingsConfigDict(env_file=Path(__file__).parents[2] / ".env", extra="ignore")

    max_upload_mb: int = 20
    storage_dir: Path = Path("data/uploads")
    # base64 of 32 bytes; empty = a random key per run (dev only: vault unreadable after restart)
    vault_master_key: str = ""
    retention_days: int = 30  # then the document, its files and its vault entry are deleted (brief §5, security)
    retention_sweep_minutes: int = 60
    # postgresql://… → Postgres for records, vault, queue, LLM call log; empty = in memory (dev/tests)
    database_url: str = ""
    llm_provider: str = ""  # Empty defaults to offline mock provider.
    llm_model: str = ""  # the vendor's model id, e.g. gemini-3.8-flash
    llm_api_key: str = ""
    llm_base_url: str = ""  # overrides the preset: self-hosted vLLM, Azure, a proxy…
    llm_extra_body: dict = {}  # vendor-specific request fields as JSON, e.g. {"reasoning_effort": "low"}
    api_keys: dict[str, str] = {}  # API key → role; env API_KEYS as JSON: {"k-123": "rehydrator"}
    run_worker: bool = True
    worker_concurrency: int = 1
    max_inline_table_rows: int = 5000
    disable_docs: bool = False
