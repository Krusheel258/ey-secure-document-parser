"""Pydantic rule configuration and output models for sale deed extraction."""

from pydantic import BaseModel

from app.core.rules import Rules, load


class DeedRules(Rules):
    """Sale-deed terminology lists loaded from ``sale_deed/rules.yaml``."""

    english_titles: list[str]
    seller_roles: list[str]
    buyer_roles: list[str]
    land_units: list[str]


class Party(BaseModel):
    """Redacted seller or buyer entity extracted from a sale deed."""

    name: str | None
    relationship: str | None  # "S/o <PERSON_2>"
    age: int | None
    address: str | None
    pan: str | None
    aadhaar: str | None


class SaleDeed(BaseModel):
    """Structured sale deed payload with PII fields tokenized or masked."""

    document_number: str | None
    registration_date: str | None
    sub_registrar_office: str | None
    sellers: list[Party]
    buyers: list[Party]
    property_description: dict[str, str | None]
    boundaries: dict[str, str | None]
    sale_consideration: str | None  # figures, as a decimal string
    sale_consideration_in_words: str | None
    stamp_duty: str | None
    registration_fee: str | None
    witnesses: list[str]


def rules() -> DeedRules:
    """Load sale-deed extraction vocabulary."""
    return load("extraction/sale_deed/rules.yaml", DeedRules)
