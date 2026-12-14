"""Shared startup validation, cryptographic wiring, and runtime dependency builders."""

import base64
import binascii
import logging
from datetime import timedelta
from functools import partial

from app.api.errors import RequestIdFilter
from app.core.config import Settings
from app.processing.classification import classifier
from app.processing.extraction.electricity_bill import extractor as electricity_bill
from app.processing.extraction.public_notice import extractor as public_notice
from app.processing.extraction.sale_deed import extractor as sale_deed
from app.processing.llm import gateway
from app.processing.llm.gateway import LlmGateway
from app.processing.llm.providers import from_settings
from app.processing.pipeline import run_pipeline
from app.processing.privacy import pii, sensitivity
from app.processing.worker import Pipeline
from app.storage import postgres
from app.storage.crypto import derive_subkey, generate_key
from app.storage.file_store import LocalFileStore
from app.storage.memory import InMemoryDocumentRepository, InMemoryJobQueue, InMemoryVault


def configure_logging() -> None:
    """Configure root logger formatting with HTTP request-ID correlation."""
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s [req=%(request_id)s] %(name)s: %(message)s",
        )
    filt = RequestIdFilter()
    for handler in root.handlers:
        if not any(isinstance(f, RequestIdFilter) for f in handler.filters):
            handler.addFilter(filt)


def check_rule_files() -> None:
    """Eagerly load and validate every YAML rule file and prompt template at startup."""
    for load in (
        classifier.default_pipeline,
        electricity_bill.rules,
        electricity_bill.templates,
        public_notice.rules,
        sale_deed.rules,
        pii.rules,
        pii.redaction,
        sensitivity.rules,
        gateway.steps,
    ):
        load()
    for name in gateway.steps():
        gateway.load_step(name)  # the prompt file exists and splits into [system] / [user]


def master_key(settings: Settings) -> bytes:
    """Decode and validate ``VAULT_MASTER_KEY`` or generate an ephemeral dev key."""
    if settings.vault_master_key:
        try:
            key = base64.b64decode(settings.vault_master_key, validate=True)
        except (ValueError, binascii.Error) as e:
            raise ValueError("VAULT_MASTER_KEY must be valid base64") from e
        if len(key) != 32:
            raise ValueError(f"VAULT_MASTER_KEY must decode to 32 bytes for AES-256 (got {len(key)})")
        return key
    if settings.database_url:
        raise ValueError("VAULT_MASTER_KEY is required when DATABASE_URL is set (base64 of 32 random bytes)")
    logging.getLogger(__name__).warning(
        "VAULT_MASTER_KEY not set: using a random key, the vault and stored files won't survive a restart"
    )
    return generate_key()


def build_storage(settings: Settings, key: bytes):
    """Instantiate repository, queue, vault, and encrypted file store from settings."""
    file_key = derive_subkey(key, "file-store")
    vault_key = derive_subkey(key, "vault")
    files = LocalFileStore(settings.storage_dir, file_key)
    retention = timedelta(days=settings.retention_days)
    if settings.database_url:
        pool = postgres.connect(settings.database_url)
        repo = postgres.PostgresDocumentRepository(pool)
        jobs = postgres.PostgresJobQueue(pool, listen_url=settings.database_url)
        vault = postgres.PostgresVault(pool, vault_key, retention)
        return pool, repo, jobs, vault, files
    logging.getLogger(__name__).warning("DATABASE_URL not set: records, vault and queue live in memory (dev only)")
    return None, InMemoryDocumentRepository(), InMemoryJobQueue(), InMemoryVault(vault_key, retention), files


def build_pipeline(settings: Settings) -> Pipeline:
    """Build the default pipeline bound to configured LLM gateway and table limits."""
    return partial(
        run_pipeline,
        gateway=LlmGateway(from_settings(settings)),
        max_inline_rows=settings.max_inline_table_rows,
    )
