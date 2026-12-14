"""Pydantic rule configuration and output models for electricity bill extraction."""

from datetime import date
from decimal import Decimal
from functools import cache

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.rules import Rules, load

# Step 2: which kind of value each field takes. PERSON comes from spaCy NER (the same engine as every other stage).
FIELD_TYPES = {
    "consumer_number": "SERVICE_NUMBER",
    "consumer_name": "PERSON",
    "service_address": "ADDRESS_LINE",
    "tariff_category": "TARIFF_CODE",
    "bill_date": "DATE_VALUE",
    "due_date": "DATE_VALUE",
    "billing_period": "DATE_VALUE",
    "previous_reading": "COUNT",
    "current_reading": "COUNT",
    "units_consumed": "COUNT",
    "fixed_charges": "AMOUNT",
    "energy_charges": "AMOUNT",
    "taxes": "AMOUNT",
    "total_amount": "AMOUNT",
}


def _known_fields(labels: dict[str, list[str]]) -> dict[str, list[str]]:
    if unknown := set(labels) - set(FIELD_TYPES):
        raise ValueError(f"unknown bill fields {sorted(unknown)}, expected some of {sorted(FIELD_TYPES)}")
    return labels


class Board(Rules):
    """Board identification keywords and field label aliases."""

    board: str
    state: str
    match_any: list[str] = Field(min_length=1)
    labels: dict[str, list[str]]  # field → label words: context that decides WHICH field a value is

    _check = field_validator("labels")(_known_fields)


class BillRules(Rules):
    """Configuration schema for ``electricity_bill/rules.yaml``."""

    charge_words: list[str]
    subtotal_words: list[str]
    credit_words: list[str]
    pii_fields: dict[str, str]
    common_labels: dict[str, list[str]]
    boards: list[Board]

    _check = field_validator("common_labels")(_known_fields)

    @model_validator(mode="after")
    def _unique_boards(self):
        names = [b.board for b in self.boards]
        if len(set(names)) != len(names):
            raise ValueError(f"duplicate board names in rules.yaml: {sorted(names)}")
        return self


class OtherCharge(BaseModel):
    """Unclassified charge line preserved so total validation remains balanced."""

    label: str
    amount: Decimal


class EbBill(BaseModel):
    """Validated structured output extracted from an Indian electricity bill."""

    board_name: str
    state: str
    consumer_number: str | None = None  # token
    consumer_name: str | None = None  # token
    service_address: str | None = None  # token
    billing_period_start: date | None = None
    billing_period_end: date | None = None
    bill_date: date | None = None
    due_date: date | None = None
    units_consumed: Decimal | None = None
    previous_reading: Decimal | None = None
    current_reading: Decimal | None = None
    tariff_category: str | None = None
    fixed_charges: Decimal | None = None
    energy_charges: Decimal | None = None
    taxes: Decimal | None = None
    total_amount: Decimal | None = None
    other_charges: list[OtherCharge] = []  # every other charge line on the bill, so the total still balances


def rules() -> BillRules:
    """Load electricity bill extraction rules."""
    return load("extraction/electricity_bill/rules.yaml", BillRules)


@cache
def templates() -> list[Board]:
    """Build per-board rule views combining board-specific and shared field labels."""
    cfg = rules()
    common = cfg.common_labels
    return [
        board.model_copy(update={
            "labels": {
                field: list(dict.fromkeys([*board.labels.get(field, []), *common.get(field, [])]))
                for field in board.labels.keys() | common.keys()
            },
        })
        for board in cfg.boards
    ]
