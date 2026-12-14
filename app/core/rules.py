"""The one reader for rule files: the business vocabulary and policies each processing slice keeps next to its
code (<slice>/rules.yaml, like Presidio's recognizer YAML inside its package). Code is the mechanism, these files
are the words. Every file is checked against its slice's model (unknown keys refused), so a typo stops startup
(app.main) naming the file and the field, instead of surfacing on the first document."""
from functools import cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

PROCESSING = Path(__file__).resolve().parent.parent / "processing"


class Rules(BaseModel):
    """Base of every rule-file model: a misspelt key is an error, not a silently ignored setting."""
    model_config = ConfigDict(extra="forbid")


class RuleFileError(ValueError):
    pass


@cache
def load[M: Rules](relative: str, model: type[M]) -> M:
    """`relative` to app/processing, e.g. "classification/rules.yaml". Read once per process."""
    try:
        return model.model_validate(yaml.safe_load((PROCESSING / relative).read_text()))
    except (OSError, yaml.YAMLError, ValidationError) as e:
        raise RuleFileError(f"rule file app/processing/{relative}: {e}") from e


def load_dir[M: Rules](relative: str, model: type[M]) -> list[M]:
    """Every *.yaml in a folder (one file per vendor, e.g. electricity boards), in name order."""
    return [load(f"{relative}/{p.name}", model) for p in sorted((PROCESSING / relative).glob("*.yaml"))]
