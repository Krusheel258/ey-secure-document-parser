"""OpenAI-compatible chat-completions HTTP adapter using the Python standard library.

Enforces bounded responses, retry with jittered exponential backoff on transient
HTTP/network failures, disabled HTTP redirects, and sanitized error messages.
"""

import json
import random
import time
import urllib.error
import urllib.request
from collections.abc import Callable

RETRY_STATUS = {429, 500, 502, 503, 504}
BACKOFF_S = (1, 2, 4)  # three retries after the first try
MAX_REPLY_BYTES = 1024 * 1024


class ProviderError(Exception):
    """Sanitized transport/provider error carrying status or reason only."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProviderError(f"HTTP redirect {code} blocked")


_OPENER = urllib.request.build_opener(_NoRedirect())


class ChatCompletionsProvider:
    """Adapter for endpoints supporting ``POST /chat/completions``."""

    def __init__(self, name: str, base_url: str, api_key: str, model: str, extra_body: dict | None = None,
                 timeout_s: float = 60, sleep: Callable[[float], None] = time.sleep) -> None:
        """Configure endpoint credentials, timeouts, and retry sleep hook."""
        self.name, self.model, self._timeout, self._sleep = name, model, timeout_s, sleep
        self._extra = extra_body or {}  # vendor knobs from config, e.g. {"reasoning_effort": "low"}
        self._url = base_url.rstrip("/") + "/chat/completions"
        auth = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._headers = {"Content-Type": "application/json"} | auth

    def complete(self, system: str, user: str, schema: dict, params: dict) -> tuple[str, dict]:
        """Request a schema-constrained completion and return ``(content, usage)``."""
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            # Gateway validates against the Pydantic schema afterwards for vendors ignoring json_schema.
            # shortcut: assumes the vendor honours json_schema; one that ignores it still gets the gateway's
            # schema validation + one retry, so a bad reply is dropped, never trusted
            "response_format": {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}},
            "temperature": params.get("temperature", 0.0),
            "max_tokens": params.get("max_tokens", 800),
        } | self._extra
        data = self._post(json.dumps(body).encode())
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise ProviderError("invalid response shape") from None
        if choice.get("finish_reason") == "length":
            # a thinking model can spend max_tokens before it answers: say so, not "invalid JSON"
            raise ProviderError("reply cut off at max_tokens")
        usage = data.get("usage") or {}
        return content, {
            "input_tokens": usage.get("prompt_tokens", 0),
            "output_tokens": usage.get("completion_tokens", 0),
        }

    def _post(self, payload: bytes) -> dict:
        request = urllib.request.Request(self._url, data=payload, method="POST", headers=self._headers)
        for wait in (*BACKOFF_S, None):
            try:
                with _OPENER.open(request, timeout=self._timeout) as response:
                    raw = response.read(MAX_REPLY_BYTES + 1)
                    if len(raw) > MAX_REPLY_BYTES:
                        raise ProviderError("reply too large")
                    try:
                        return json.loads(raw)
                    except json.JSONDecodeError:
                        raise ProviderError("invalid JSON response") from None
            except ProviderError:
                raise
            except urllib.error.HTTPError as e:
                if e.code not in RETRY_STATUS or wait is None:
                    raise ProviderError(f"HTTP {e.code}") from None
            except (urllib.error.URLError, TimeoutError):
                if wait is None:
                    raise ProviderError("unreachable") from None
            delay = wait * random.uniform(0.8, 1.2) if self._sleep is time.sleep else wait
            self._sleep(delay)
        raise ProviderError("unreachable")  # not reached: the loop returns or raises
