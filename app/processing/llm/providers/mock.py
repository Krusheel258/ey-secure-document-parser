class MockProvider:
    """Test double and offline default: answers with fixed replies and keeps every prompt it was sent,
    so a test can prove what did (and did not) reach the "LLM"."""
    name, model = "mock", "mock-1"

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies) or ["{}"]  # one per call; the last one repeats
        self.sent: list[tuple[str, str]] = []  # (system, user) per call

    def complete(self, system: str, user: str, schema: dict, params: dict) -> tuple[str, dict]:
        self.sent.append((system, user))
        return self.replies[min(len(self.sent), len(self.replies)) - 1], {"input_tokens": 0, "output_tokens": 0}
