"""Trace of one LLM call: every step it took, in order, with timing and result. Never any prompt or reply text."""

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime


class CallTrace:
    """Collects spans (timed steps) and call-level attributes, then closes into one JSON-safe dict."""

    def __init__(self, **attributes: object) -> None:
        """Open the trace with the facts known before the call (step, version, provider, model)."""
        self._start = time.perf_counter()
        self.attributes: dict = {"stage": "llm", "trace_id": uuid.uuid4().hex,
                                 "started_at": datetime.now(UTC).isoformat(timespec="milliseconds"), **attributes}
        self.spans: list[dict] = []

    def _ms(self) -> int:
        return round((time.perf_counter() - self._start) * 1000)

    @contextmanager
    def span(self, name: str, **attributes: object) -> Iterator[dict]:
        """Time one step; the caller adds its results to the yielded dict. An exception marks it ``error``."""
        span = {"name": name, "start_ms": self._ms(), "status": "ok", **attributes}
        self.spans.append(span)
        try:
            yield span
        except BaseException:
            if span["status"] == "ok":
                span["status"] = "error"
            raise
        finally:
            span["duration_ms"] = self._ms() - span["start_ms"]

    def close(self, outcome: str) -> dict:
        """Return the finished trace; tokens and provider time are summed over every attempt."""
        calls = [s for s in self.spans if s["name"] == "generate"]
        totals = {
            "attempts": len(calls),
            "latency_ms": sum(s["duration_ms"] for s in calls),
            "input_tokens": sum(s.get("input_tokens", 0) for s in calls),
            "output_tokens": sum(s.get("output_tokens", 0) for s in calls),
        } if calls else {}
        return self.attributes | totals | {"outcome": outcome, "llm_used": outcome == "ok",
                                           "duration_ms": self._ms(), "spans": self.spans}
