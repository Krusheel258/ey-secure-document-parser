"""Any LLM that speaks the chat-completions protocol (POST /chat/completions, first published by OpenAI, now
offered by Gemini, Groq, OpenRouter, Mistral, Ollama, vLLM…). Named for the protocol, not a vendor: most vendors
expose it, so one adapter + a base URL covers them: switching vendor is
config (LLM_PROVIDER / LLM_BASE_URL, LLM_API_KEY, LLM_MODEL), not code. Standard library only (a plain HTTPS POST).
JSON reply constrained by the step's schema; retries with backoff + jitter on rate limits, server errors and timeouts
(brief §5, reliability); redirects blocked; an error never carries the prompt."""
import json
import random
import time
import urllib.error
import urllib.request
from collections.abc import Callable

RETRY_STATUS = {429, 500, 502, 503, 504}
BACKOFF_S = (1, 2, 4)  # three retries after the first try
MAX_REPLY_BYTES = 1024 * 1024  # cap provider reply payload size


class ProviderError(Exception):
    """Raised with a status code only: a vendor's error body can quote the request."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProviderError(f"HTTP redirect {code} blocked")


_OPENER = urllib.request.build_opener(_NoRedirect())


class ChatCompletionsProvider:
    def __init__(self, name: str, base_url: str, api_key: str, model: str, extra_body: dict | None = None,
                 timeout_s: float = 60, sleep: Callable[[float], None] = time.sleep) -> None:
        self.name, self.model, self._timeout, self._sleep = name, model, timeout_s, sleep
        self._extra = extra_body or {}  # vendor knobs from config, e.g. {"reasoning_effort": "low"}
        self._url = base_url.rstrip("/") + "/chat/completions"
        auth = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._headers = {"Content-Type": "application/json"} | auth

    def complete(self, system: str, user: str, schema: dict, params: dict) -> tuple[str, dict]:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            # shortcut: assumes the vendor honours json_schema; one that ignores it still gets the gateway's
            # schema validation + one retry, so a bad reply is dropped, never trusted
            "response_format": {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}},
            "temperature": params.get("temperature", 0.0),
            "max_tokens": params.get("max_tokens", 800),
        } | self._extra
        data = self._post(json.dumps(body).encode())
        if data["choices"][0].get("finish_reason") == "length":
            # a thinking model can spend max_tokens before it answers: say so, not "invalid JSON"
            raise ProviderError("reply cut off at max_tokens")
        usage = data.get("usage") or {}
        return data["choices"][0]["message"]["content"] or "", {"input_tokens": usage.get("prompt_tokens", 0),
                                                                "output_tokens": usage.get("completion_tokens", 0)}

    def _post(self, payload: bytes) -> dict:
        request = urllib.request.Request(self._url, data=payload, method="POST", headers=self._headers)
        for wait in (*BACKOFF_S, None):
            try:
                with _OPENER.open(request, timeout=self._timeout) as response:
                    raw = response.read(MAX_REPLY_BYTES + 1)
                    if len(raw) > MAX_REPLY_BYTES:
                        raise ProviderError("reply too large")
                    return json.loads(raw)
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
