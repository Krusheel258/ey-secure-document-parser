"""Prompt-injection guard for document text (brief §4.5). Two parts:
- flags: phrases that try to give the model orders. Flagged, not blocked: the call still runs, boxed in by the
  system prompt + the reply schema, and the trace shows the warning (a reviewer can see it was noticed).
- defuse: a document can't close its own <document> data block and write outside it."""
import re

FLAGS = {
    "ignore_instructions": (r"\b(ignore|disregard|forget)\b.{0,30}\b(previous|prior|above|earlier|all)\b.{0,20}"
                            r"\b(instructions?|prompts?|rules)\b"),
    "role_change": r"\b(you are now|act as|pretend to be|from now on you)\b",
    "prompt_leak": r"\b(reveal|show|print|repeat)\b.{0,30}\b(system prompt|your (instructions|prompt|rules))\b",
    "new_instructions": r"\b(new|updated) instructions\s*:",
    "tag_breakout": r"</?\s*document\s*>",
}


def flags(text: str) -> list[str]:
    return [name for name, pattern in FLAGS.items() if re.search(pattern, text, re.IGNORECASE)]


def defuse(text: str) -> str:
    return re.sub(FLAGS["tag_breakout"], "[document-tag removed]", text, flags=re.IGNORECASE)
