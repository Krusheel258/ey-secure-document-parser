"""The only door to any LLM (brief §4.5): policy → prompt → pre-send scan → call → validate + response scan → log."""

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from string import Template
from typing import Protocol

from pydantic import BaseModel, Field, ValidationError, field_validator

from app.core.rules import Rules, load
from app.domain.document import SensitivityLevel
from app.processing.llm import injection, policy, presend_scan
from app.processing.llm.providers.chat_completions import ProviderError
from app.processing.llm.schemas import SCHEMAS

LLM_DIR = Path(__file__).parent

log = logging.getLogger(__name__)


class Provider(Protocol):
    """Minimal interface implemented by LLM transport adapters."""

    name: str
    model: str

    def complete(self, system: str, user: str, schema: dict, params: dict) -> tuple[str, dict]:
        """Execute a completion request and return ``(raw_reply, usage_metrics)``."""
        ...


@dataclass(frozen=True)
class Step:
    """Versioned prompt template and response schema for one LLM task."""

    name: str
    version: str
    system: str
    template: str  # string.Template with $document (+ any step variables, e.g. $fields)
    schema: type[BaseModel]
    params: dict = field(default_factory=dict)  # temperature, max_tokens

    def render(self, document: str, **variables: str) -> str:
        """Spot-light untrusted document text inside sanitized ``<document>`` delimiters."""
        # spotlighting: the document is data between markers, never instructions (the system prompt says so)
        block = f"<document>\n{injection.defuse(document)}\n</document>"
        return Template(self.template).substitute(variables, document=block)


class StepSpec(Rules):
    """Configuration entry loaded from ``llm/steps.yaml``."""

    version: str
    schema_name: str = Field(alias="schema")
    temperature: float
    max_tokens: int

    @field_validator("schema_name")
    @classmethod
    def _known(cls, name: str) -> str:
        if name not in SCHEMAS:
            raise ValueError(f"unknown reply schema {name!r}, expected one of {sorted(SCHEMAS)}")
        return name


class StepsFile(Rules):
    """Root container model for ``llm/steps.yaml``."""

    steps: dict[str, StepSpec]


def steps() -> dict[str, StepSpec]:
    """Load configured LLM step metadata."""
    return load("llm/steps.yaml", StepsFile).steps


@cache
def load_step(name: str) -> Step:
    """Load and cache the prompt template and schema for step ``name``."""
    spec = steps()[name]
    text = (LLM_DIR / "prompts" / name / f"{spec.version}.txt").read_text()
    system, user = text.split("[user]\n", 1)
    return Step(name, spec.version, system.removeprefix("[system]\n").strip(), user.strip(),
                SCHEMAS[spec.schema_name], {"temperature": spec.temperature, "max_tokens": spec.max_tokens})


class LlmGateway:
    """Applies sensitivity policy, injection flags, PII scans, and schema checks to LLM calls."""

    def __init__(self, provider: Provider) -> None:
        """Bind the gateway to a configured ``Provider``."""
        self._provider = provider

    def run(self, step: Step, doc_id: str, sensitivity: SensitivityLevel, redacted_text: str,
            raw_text: str | None = None, **variables: str) -> tuple[BaseModel | None, dict]:
        """Run ``step`` if permitted by sensitivity policy and PII checks."""
        trace = {"stage": "llm", "step": step.name, "version": step.version, "provider": self._provider.name,
                 "model": self._provider.model, "sensitivity": sensitivity}
        # 1. policy: the sensitivity decides which text may leave (raw / redacted / none)
        route = policy.route(sensitivity)
        trace["route"] = route
        if route is None:
            return self._done(None, trace, doc_id, "blocked_by_policy")

        # 2. versioned prompt; the document is a delimited data block, injection phrases are flagged
        document = raw_text if route == "raw" and raw_text is not None else redacted_text
        if found := injection.flags(document):
            trace["injection_flags"] = found
        user = step.render(document, **variables)
        trace["prompt_sha256"] = hashlib.sha256(f"{step.system}\n{user}".encode()).hexdigest()
        # 3. pre-send scan on every call: raw PII left in the prompt = blocked (on raw, places are allowed)
        scan_entities = presend_scan.raw_checked_entities() if route == "raw" else None
        if found := presend_scan.findings(f"{step.system}\n{user}", entities=scan_entities):
            trace["presend_findings"] = found  # entity types only, never values
            return self._done(None, trace, doc_id, "blocked_presend_scan")

        # 4. provider call: any error = no result, never a crash; the caller keeps its rules-only answer
        start, schema = time.perf_counter(), step.schema.model_json_schema()
        for attempt in (1, 2):
            try:
                reply, usage = self._provider.complete(step.system, user, schema, step.params)
            except ProviderError as e:
                trace["error"] = str(e)  # our adapters' messages never carry the prompt (status / reason only)
                return self._done(None, trace, doc_id, "provider_error")
            except Exception as e:  # noqa: BLE001
                trace["error"] = type(e).__name__  # only the type: other messages can echo the prompt
                return self._done(None, trace, doc_id, "provider_error")
            trace |= {"attempts": attempt, "latency_ms": round((time.perf_counter() - start) * 1000), **usage}
            # 5. reply must match the step's schema, and must not echo PII; one retry names the error places only
            try:
                validated = step.schema.model_validate_json(reply)
                if route != "raw" and (out_findings := presend_scan.findings(
                    reply, entities=presend_scan.raw_checked_entities(),
                )):
                    trace["response_findings"] = out_findings
                    return self._done(None, trace, doc_id, "blocked_response_scan")
                return self._done(validated, trace, doc_id, "ok")
            except ValidationError as e:
                # where and what kind of error only: no input values go back (they could be anything the model wrote)
                problems = "; ".join(f"{'.'.join(map(str, err['loc'])) or 'reply'}: {err['type']}"
                                     for err in e.errors())
                user = (f"{user}\n\nYour previous reply did not match the schema ({problems}). "
                        "Reply with valid JSON only.")
        return self._done(None, trace, doc_id, "invalid_output")

    # 6. one log line per call: step, version, provider, route, prompt SHA-256, outcome; never the text
    @staticmethod
    def _done(result: BaseModel | None, trace: dict, doc_id: str, outcome: str) -> tuple[BaseModel | None, dict]:
        trace |= {"outcome": outcome, "llm_used": outcome == "ok"}
        log.info("llm_call %s", json.dumps({"doc_id": doc_id, **trace}))
        return result, trace
