"""Pydantic rule configuration and output model for public notice extraction."""

from pydantic import BaseModel, Field

from app.core.rules import Rules, load


class NoticeRules(Rules):
    """Heading and authority vocabulary loaded from ``public_notice/rules.yaml``."""

    titles: list[str]
    authority_starts: list[str]
    authority_contains: list[str]
    not_authority: list[str]


class PublicNotice(BaseModel):
    """Validated structured metadata extracted from a public notice."""

    title: str | None = Field(None, max_length=300)
    issuing_authority: str | None = Field(None, max_length=300)
    date: str | None = None
    reference_number: str | None = Field(None, max_length=150)
    summary: str | None = Field(None, max_length=800)


def rules() -> NoticeRules:
    """Load public notice extraction rules."""
    return load("extraction/public_notice/rules.yaml", NoticeRules)
