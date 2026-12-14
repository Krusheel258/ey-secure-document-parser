"""Validated YAML rule loader for processing slices.

Each processing package stores domain vocabulary and policy configuration in
adjacent YAML files. Files are validated strictly against Pydantic models at
startup so typos fail fast instead of surfacing on the first document.
"""

from functools import cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

PROCESSING = Path(__file__).resolve().parent.parent / "processing"


class Rules(BaseModel):
    """Base schema for YAML rule files; rejects unknown keys."""

    model_config = ConfigDict(extra="forbid")


class RuleFileError(ValueError):
    """Raised when a YAML rule file cannot be read, parsed, or validated."""


@cache
def load[M: Rules](relative: str, model: type[M]) -> M:
    """Load and cache a validated rule file relative to ``app/processing``."""
    try:
        return model.model_validate(yaml.safe_load((PROCESSING / relative).read_text()))
    except (OSError, yaml.YAMLError, ValidationError) as e:
        raise RuleFileError(f"rule file app/processing/{relative}: {e}") from e


def load_dir[M: Rules](relative: str, model: type[M]) -> list[M]:
    """Load all ``*.yaml`` files inside a directory in sorted filename order."""
    return [load(f"{relative}/{p.name}", model) for p in sorted((PROCESSING / relative).glob("*.yaml"))]
