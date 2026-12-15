"""LLM tasks: which prompt version is live, and the prompt, settings and reply schema it stands for."""

from dataclasses import dataclass, field
from functools import cache
from string import Template

from pydantic import BaseModel, Field, field_validator

from app.core.rules import Rules, load
from app.processing.llm.guards import injection
from app.processing.llm.schemas import SCHEMAS


@dataclass(frozen=True)
class Step:
    """Versioned prompt template and response schema for one LLM task."""

    name: str
    version: str
    system: str
    template: str
    schema: type[BaseModel]
    params: dict = field(default_factory=dict)

    def render(self, document: str, **variables: str) -> str:
        """Put the untrusted document text inside defused ``<document>`` delimiters."""
        block = f"<document>\n{injection.defuse(document)}\n</document>"
        return Template(self.template).substitute(variables, document=block)


class PromptFile(Rules):
    """One ``prompts/<step>/<version>.yaml``."""

    schema_name: str = Field(alias="schema")
    temperature: float
    max_tokens: int
    system: str
    user: str

    @field_validator("schema_name")
    @classmethod
    def _known(cls, name: str) -> str:
        if name not in SCHEMAS:
            raise ValueError(f"unknown reply schema {name!r}, expected one of {sorted(SCHEMAS)}")
        return name

    @field_validator("user")
    @classmethod
    def _has_document(cls, user: str) -> str:
        if "$document" not in user:
            raise ValueError("the user prompt must contain $document")
        return user


class StepsFile(Rules):
    """``llm/steps.yaml``: step name → live prompt version."""

    live: dict[str, str]


def live_versions() -> dict[str, str]:
    """Return the live prompt version of every LLM step."""
    return load("llm/steps.yaml", StepsFile).live


@cache
def load_step(name: str, version: str | None = None) -> Step:
    """Load step ``name`` at its live version, or at an older one to compare or replay."""
    version = version or live_versions()[name]
    prompt = load(f"llm/prompts/{name}/{version}.yaml", PromptFile)
    return Step(name, version, prompt.system.strip(), prompt.user.strip(), SCHEMAS[prompt.schema_name],
                {"temperature": prompt.temperature, "max_tokens": prompt.max_tokens})
