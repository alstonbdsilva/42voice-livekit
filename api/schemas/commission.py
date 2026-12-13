"""Request bodies for the super-admin commission routes (partner-design.md 6.2)."""

from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator


class TierIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    min_gbp_minor: int = Field(ge=0)
    package_bps: int = Field(ge=0, le=10000)
    topup_bps: int = Field(ge=0, le=10000)


class TiersBody(BaseModel):
    tiers: list[TierIn]


class FxRatesBody(BaseModel):
    rates: dict[str, Decimal]


class OverrideBody(BaseModel):
    """`{rate_bps}` sets both categories; `{package_bps, topup_bps}` sets each
    (a missing or null one clears). `{}` or nulls clear the override."""

    rate_bps: Optional[int] = Field(None, ge=0, le=10000)
    package_bps: Optional[int] = Field(None, ge=0, le=10000)
    topup_bps: Optional[int] = Field(None, ge=0, le=10000)

    @model_validator(mode="after")
    def _not_mixed(self):
        if "rate_bps" in self.model_fields_set and (
            {"package_bps", "topup_bps"} & self.model_fields_set
        ):
            raise ValueError("send rate_bps or package_bps/topup_bps, not both")
        return self


class TrialCapBody(BaseModel):
    value: int = Field(ge=0, le=100000)


class CloseBody(BaseModel):
    period: str
    partner_org_id: Optional[int] = None


class MarkPaidBody(BaseModel):
    paid_reference: str = Field(min_length=1, max_length=256)
    paid_note: Optional[str] = Field(None, max_length=1024)
    paid_at: Optional[datetime] = None


class ManualFeeBody(BaseModel):
    client_org_id: int
    amount_minor: int = Field(gt=0)
    tax_minor: int = Field(0, ge=0)
    currency: str = Field(min_length=3, max_length=3)
    description: str = Field(min_length=1, max_length=512)
    idempotency_key: str = Field(min_length=1, max_length=128)
    paid_at: Optional[datetime] = None

    @model_validator(mode="after")
    def _tax(self):
        if self.tax_minor >= self.amount_minor:
            raise ValueError("tax_minor must be less than amount_minor")
        return self


class AdjustmentBody(BaseModel):
    partner_org_id: int
    currency: str = Field(min_length=3, max_length=3)
    amount_minor: int
    category: Literal["package", "topup"]
    reason: str = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def _nonzero(self):
        if self.amount_minor == 0:
            raise ValueError("amount_minor must not be zero")
        return self


class RelinkBody(BaseModel):
    partner_org_id: Optional[int] = None
    reason: str = Field(min_length=1, max_length=512)
