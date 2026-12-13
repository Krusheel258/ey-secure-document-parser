"""The ONLY door to any LLM (§4.5). Every call, in this order:
    1. policy by sensitivity → which text may go (raw / redacted / none)
    2. render the versioned prompt; the document sits in a delimited data block, instructions only in system
    3. pre-send scan of the final prompt → any raw PII left = blocked (fail closed)
    4. provider call (any error = no result, never a crash)
    5. validate the reply against the step's schema (allow-listed fields only)
    6. log + trace: step, version, provider, route, prompt SHA-256, outcome. Never the text.
A None result means "no LLM help": the caller keeps its rules-only answer (graceful degradation)."""
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from string import Template
from typing import Protocol

from pydantic import BaseModel, ValidationError

from app.processing.llm import policy, presend_scan

log = logging.getLogger(__name__)


class Provider(Protocol):
    name: str
    model: str

    def complete(self, system: str, user: str, schema: dict) -> tuple[str, dict]: ...  # (reply text, usage)


@dataclass(frozen=True)
class Step:
    """One LLM task. A new wording is a new version, the old one kept, so every logged call can be traced back."""
    name: str
    version: str
    system: str
    template: str  # string.Template with $document
    schema: type[BaseModel]

    def render(self, document: str) -> str:
        # spotlighting: the document is data between markers, never instructions (the system prompt says so)
        return Template(self.template).substitute(document=f"<document>\n{document}\n</document>")


class LlmGateway:
    def __init__(self, provider: Provider) -> None:
        self._provider = provider

    def run(self, step: Step, doc_id: str, sensitivity: str, redacted_text: str,
            raw_text: str | None = None) -> tuple[BaseModel | None, dict]:
        """Returns (validated reply or None, trace step)."""
        trace = {"stage": "llm", "step": step.name, "version": step.version, "provider": self._provider.name,
                 "model": self._provider.model, "sensitivity": sensitivity}
        route = policy.route(sensitivity)
        trace["route"] = route
        if route is None:
            return self._done(None, trace, doc_id, "blocked_by_policy")

        user = step.render(raw_text if route == "raw" and raw_text is not None else redacted_text)
        trace["prompt_sha256"] = hashlib.sha256(f"{step.system}\n{user}".encode()).hexdigest()
        if route != "raw" and (found := presend_scan.findings(f"{step.system}\n{user}")):
            trace["presend_findings"] = found  # entity types only, never values
            return self._done(None, trace, doc_id, "blocked_presend_scan")

        start = time.perf_counter()
        try:
            reply, usage = self._provider.complete(step.system, user, step.schema.model_json_schema())
        except Exception as e:
            trace["error"] = type(e).__name__  # only the type: messages can echo the prompt
            return self._done(None, trace, doc_id, "provider_error")
        trace |= {"latency_ms": round((time.perf_counter() - start) * 1000), **usage}

        try:
            return self._done(step.schema.model_validate_json(reply), trace, doc_id, "ok")
        except ValidationError:
            return self._done(None, trace, doc_id, "invalid_output")

    @staticmethod
    def _done(result: BaseModel | None, trace: dict, doc_id: str, outcome: str) -> tuple[BaseModel | None, dict]:
        trace |= {"outcome": outcome, "llm_used": outcome == "ok"}
        log.info("llm_call %s", json.dumps({"doc_id": doc_id, **trace}))
        return result, trace
