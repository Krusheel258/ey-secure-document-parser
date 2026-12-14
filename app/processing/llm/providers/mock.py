"""Deterministic offline LLM test double recording outgoing prompts."""


class MockProvider:
    """In-memory provider returning canned replies and capturing sent prompts."""

    name, model = "mock", "mock-1"

    def __init__(self, *replies: str) -> None:
        """Initialize with ordered JSON reply strings (repeats final item)."""
        self.replies = list(replies) or ["{}"]  # one per call; the last one repeats
        self.sent: list[tuple[str, str]] = []  # (system, user) per call

    def complete(self, system: str, user: str, schema: dict, params: dict) -> tuple[str, dict]:
        """Record ``(system, user)`` and return the next scripted reply."""
        self.sent.append((system, user))
        return self.replies[min(len(self.sent), len(self.replies)) - 1], {"input_tokens": 0, "output_tokens": 0}
