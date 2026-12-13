"""Google Gemini over its REST API, with the standard library only (no SDK: the gateway is the only caller, and a
plain HTTPS POST keeps the dependency list short). JSON mode + the step's schema in the request; retries with
backoff on rate limits and server errors (§5 reliability); an error never carries the prompt."""
import json
import time
import urllib.error
import urllib.request

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
RETRY_STATUS = {429, 500, 502, 503, 504}
BACKOFF_S = (1, 2, 4)  # three retries after the first try


class ProviderError(Exception):
    """Raised with a status code only: Gemini's error body can quote the request."""


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout_s: float = 60, sleep=time.sleep) -> None:
        self.model, self._key, self._timeout, self._sleep = model, api_key, timeout_s, sleep

    def complete(self, system: str, user: str, schema: dict, params: dict) -> tuple[str, dict]:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema,
                                 "temperature": params.get("temperature", 0.0),
                                 "maxOutputTokens": params.get("max_tokens", 800)},
        }
        data = self._post(json.dumps(body).encode())
        text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        usage = data.get("usageMetadata", {})
        return text, {"input_tokens": usage.get("promptTokenCount", 0),
                      "output_tokens": usage.get("candidatesTokenCount", 0)}

    def _post(self, payload: bytes) -> dict:
        request = urllib.request.Request(URL.format(model=self.model), data=payload, method="POST",
                                         headers={"Content-Type": "application/json", "x-goog-api-key": self._key})
        for attempt, wait in enumerate((*BACKOFF_S, None)):
            try:
                with urllib.request.urlopen(request, timeout=self._timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as e:
                if e.code not in RETRY_STATUS or wait is None:
                    raise ProviderError(f"HTTP {e.code}") from None
            except (urllib.error.URLError, TimeoutError):
                if wait is None:
                    raise ProviderError("unreachable") from None
            self._sleep(wait)
        raise ProviderError("unreachable")  # not reached: the loop returns or raises
