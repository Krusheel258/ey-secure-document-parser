from pathlib import Path

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Read from env vars (e.g. MAX_UPLOAD_MB=5, STORAGE_DIR=/var/data), so no config or secret lives in code."""

    max_upload_mb: int = 20
    storage_dir: Path = Path("data/uploads")
    vault_master_key: str = ""  # base64 of 32 bytes; empty = a random key per run (dev only: vault unreadable after restart)
    vault_retention_days: int = 30
    api_keys: dict[str, str] = {}  # API key → role; env API_KEYS as JSON: {"k-123": "rehydrator"}
