class MockProvider:
    """Test double and offline default: answers with a fixed reply and keeps every prompt it was sent,
    so a test can prove what did (and did not) reach the "LLM"."""
    name, model = "mock", "mock-1"

    def __init__(self, reply: str = "{}") -> None:
        self.reply = reply
        self.sent: list[tuple[str, str]] = []  # (system, user) per call

    def complete(self, system: str, user: str, schema: dict) -> tuple[str, dict]:
        self.sent.append((system, user))
        return self.reply, {"input_tokens": 0, "output_tokens": 0}
