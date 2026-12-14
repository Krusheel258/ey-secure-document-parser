"""Which LLM the gateway talks to: chosen by config, never by code.

LLM_PROVIDER = a preset name below (only fills in the base URL) or any name with LLM_BASE_URL set;
empty or "mock" = the offline mock. A new vendor = one line here, or no line at all with LLM_BASE_URL."""
from app.core.config import Settings
from app.processing.llm.providers.chat_completions import ChatCompletionsProvider
from app.processing.llm.providers.mock import MockProvider

# each vendor's chat-completions endpoint, from its docs
BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "mistral": "https://api.mistral.ai/v1",
    "ollama": "http://localhost:11434/v1",  # local: no key needed
}


def from_settings(settings: Settings) -> ChatCompletionsProvider | MockProvider:
    name = settings.llm_provider.strip().lower()
    if name in ("", "mock"):
        return MockProvider()
    base_url = settings.llm_base_url or BASE_URLS.get(name)
    if not base_url or not base_url.startswith(("https://", "http://")) or not settings.llm_model:
        # fail loud at startup, not silently on the first document
        raise ValueError(f"LLM_PROVIDER={name!r} needs LLM_MODEL and a known name or an http(s) LLM_BASE_URL "
                         f"(known: {', '.join(BASE_URLS)})")
    return ChatCompletionsProvider(name, base_url, settings.llm_api_key, settings.llm_model, settings.llm_extra_body)
