from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from env vars (e.g. MAX_UPLOAD_MB=5, STORAGE_DIR=/var/data), so no config or secret lives in code.
    A local `.env` file (never committed) fills in anything the environment doesn't set; real env vars win."""

    model_config = SettingsConfigDict(env_file=Path(__file__).parents[2] / ".env", extra="ignore")  # project root, from any folder  # extra: keys for later steps don't break startup

    max_upload_mb: int = 20
    storage_dir: Path = Path("data/uploads")
    vault_master_key: str = ""  # base64 of 32 bytes; empty = a random key per run (dev only: vault unreadable after restart)
    vault_retention_days: int = 30
    gemini_api_key: str = ""
    llm_provider: str = "auto"  # auto = gemini when a key is set, else mock (stated in README: §4.5 "state this clearly")
    llm_model: str = "gemini-3.8-flash"
    api_keys: dict[str, str] = {}  # API key → role; env API_KEYS as JSON: {"k-123": "rehydrator"}
