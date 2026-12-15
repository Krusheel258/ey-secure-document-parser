"""The only door to any LLM (brief §4.5): policy → prompt → PII scan → call → check the reply. Every call is traced."""

import hashlib
import json
import logging
from typing import Protocol

from pydantic import BaseModel, ValidationError

from app.domain.document import SensitivityLevel
from app.processing.llm.guards import injection, pii_scan, policy
from app.processing.llm.providers.chat_completions import ProviderError
from app.processing.llm.steps import Step
from app.processing.llm.trace import CallTrace

MAX_ATTEMPTS = 2  # one retry when the reply does not match the schema
MAX_DOCUMENT_CHARS = 40_000  # about 15 pages; a longer text is skipped, because half a document gives a wrong summary

log = logging.getLogger(__name__)


class Provider(Protocol):
    """Minimal interface implemented by LLM transport adapters."""

    name: str
    model: str

    def complete(self, system: str, user: str, schema: dict, params: dict) -> tuple[str, dict]:
        """Execute a completion request and return ``(raw_reply, usage_metrics)``."""
        ...


class _Stopped(Exception):
    """The call ends here without a result; ``outcome`` says why."""

    def __init__(self, outcome: str) -> None:
        super().__init__(outcome)
        self.outcome = outcome


class LlmGateway:
    """Applies sensitivity policy, injection flags, PII scans, and schema checks to LLM calls."""

    def __init__(self, provider: Provider) -> None:
        """Bind the gateway to a configured ``Provider``."""
        self._provider = provider

    def run(self, step: Step, doc_id: str, sensitivity: SensitivityLevel, redacted_text: str,
            raw_text: str | None = None, **variables: str) -> tuple[BaseModel | None, dict]:
        """Run ``step`` and return ``(reply or None, trace)``; a failed call never raises."""
        trace = CallTrace(step=step.name, version=step.version, provider=self._provider.name,
                          model=self._provider.model, sensitivity=sensitivity)
        try:
            route = self._route(sensitivity, trace)
            user = self._prompt(step, raw_text if route == "raw" and raw_text is not None else redacted_text,
                                variables, trace)
            self._scan_prompt(f"{step.system}\n{user}", route, trace)
            result, outcome = self._ask(step, user, route, trace), "ok"
        except _Stopped as stop:
            result, outcome = None, stop.outcome
        record = trace.close(outcome)
        log.info("llm_call %s", json.dumps({"doc_id": doc_id, **record}))
        return result, record

    @staticmethod
    def _route(sensitivity: SensitivityLevel, trace: CallTrace) -> str:
        """Decide which text may leave: raw, redacted, or none."""
        with trace.span("policy") as span:
            route = policy.route(sensitivity)
            trace.attributes["route"] = span["route"] = route
            if route is None:
                span["status"] = "blocked"
                raise _Stopped("blocked_by_policy")
            return route

    @staticmethod
    def _prompt(step: Step, document: str, variables: dict[str, str], trace: CallTrace) -> str:
        """Render the prompt; injection phrases in the document are flagged, not blocked."""
        with trace.span("build_prompt") as span:
            if len(document) > MAX_DOCUMENT_CHARS:
                span["status"] = "blocked"
                raise _Stopped("document_too_long")
            if found := injection.flags(document):
                trace.attributes["injection_flags"] = span["injection_flags"] = found
            user = step.render(document, **variables)
            digest = hashlib.sha256(f"{step.system}\n{user}".encode()).hexdigest()
            trace.attributes["prompt_sha256"] = digest
            span["prompt_chars"] = len(step.system) + len(user)
            return user

    @staticmethod
    def _scan_prompt(prompt: str, route: str, trace: CallTrace) -> None:
        """Block the call when personal data is still in the prompt (on raw, places are allowed)."""
        with trace.span("presend_scan") as span:
            entities = pii_scan.raw_checked_entities() if route == "raw" else None
            if found := pii_scan.findings(prompt, entities):
                trace.attributes["presend_findings"] = span["findings"] = found  # entity types only, never values
                span["status"] = "blocked"
                raise _Stopped("blocked_presend_scan")

    def _ask(self, step: Step, user: str, route: str, trace: CallTrace) -> BaseModel:
        """Call the model and check its reply, with one retry that names only the schema errors."""
        prompt = user
        for attempt in range(1, MAX_ATTEMPTS + 1):
            reply = self._generate(step, prompt, attempt, trace)
            with trace.span("check_reply", attempt=attempt) as span:
                try:
                    validated = step.schema.model_validate_json(reply)
                except ValidationError as e:
                    # where and what kind of error only: the model's own values never go back or into the trace
                    problems = "; ".join(f"{'.'.join(map(str, err['loc'])) or 'reply'}: {err['type']}"
                                         for err in e.errors())
                    span["status"] = "invalid"
                    span["errors"] = len(e.errors())
                    prompt = (f"{user}\n\nYour previous reply did not match the schema ({problems}). "
                              "Reply with valid JSON only.")
                    continue
                if route != "raw" and (found := pii_scan.findings(reply, pii_scan.raw_checked_entities())):
                    trace.attributes["response_findings"] = span["findings"] = found
                    span["status"] = "blocked"
                    raise _Stopped("blocked_response_scan")
                return validated
        raise _Stopped("invalid_output")

    def _generate(self, step: Step, prompt: str, attempt: int, trace: CallTrace) -> str:
        """One provider call; any error means no result, and the caller keeps its rules-only answer."""
        with trace.span("generate", attempt=attempt, **step.params) as span:
            try:
                reply, usage = self._provider.complete(step.system, prompt, step.schema.model_json_schema(),
                                                       step.params)
            except Exception as e:  # noqa: BLE001
                # our adapters' messages carry status or reason only; any other message could echo the prompt
                error = str(e) if isinstance(e, ProviderError) else type(e).__name__
                trace.attributes["error"] = span["error"] = error
                raise _Stopped("provider_error") from None
            span |= usage
            return reply
