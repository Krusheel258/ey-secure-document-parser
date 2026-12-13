from pathlib import Path

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Read from env vars (e.g. MAX_UPLOAD_MB=5, STORAGE_DIR=/var/data), so no config or secret lives in code."""

    max_upload_mb: int = 20
    storage_dir: Path = Path("data/uploads")
