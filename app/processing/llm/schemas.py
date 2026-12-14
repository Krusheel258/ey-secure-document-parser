"""The reply shape each LLM step may return: allow-listed fields only (extra = rejected), real types, short text.
A reply that doesn't fit is never used (brief §4.5: schema-validated output; also limits what an injected
instruction can do)."""
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoticeSummary(Reply):
    title: str | None = Field(None, max_length=200)
    issuing_authority: str | None = Field(None, max_length=200)
    notice_date: date | None = None
    reference_number: str | None = Field(None, max_length=100)
    summary: str = Field(max_length=800)


class EbBillFill(Reply):
    """Only the non-PII bill fields: names, numbers and addresses stay with the rules + tokens."""
    billing_period_start: date | None = None
    billing_period_end: date | None = None
    bill_date: date | None = None
    due_date: date | None = None
    units_consumed: Decimal | None = None
    previous_reading: Decimal | None = None
    current_reading: Decimal | None = None
    tariff_category: str | None = Field(None, max_length=50)
    fixed_charges: Decimal | None = None
    energy_charges: Decimal | None = None
    taxes: Decimal | None = None
    total_amount: Decimal | None = None


SCHEMAS: dict[str, type[Reply]] = {"NoticeSummary": NoticeSummary, "EbBillFill": EbBillFill}
