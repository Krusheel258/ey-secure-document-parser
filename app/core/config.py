"""Application configuration loaded from environment variables and `.env`."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings populated from environment variables or a local `.env` file."""

    # Extra env keys are ignored so shared deployment environments do not break startup.
    model_config = SettingsConfigDict(env_file=Path(__file__).parents[2] / ".env", extra="ignore")

    max_upload_mb: int = 20
    storage_dir: Path = Path("data/uploads")
    # Base64-encoded 32-byte master key; empty generates an ephemeral key for local dev/tests.
    vault_master_key: str = ""
    retention_days: int = 30
    retention_sweep_minutes: int = 60
    database_url: str = ""
    llm_provider: str = ""  # Empty defaults to offline mock provider.
    llm_model: str = ""
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_extra_body: dict = {}
    api_keys: dict[str, str] = {}
    run_worker: bool = True
    worker_concurrency: int = 1
    max_inline_table_rows: int = 5000
    disable_docs: bool = False
