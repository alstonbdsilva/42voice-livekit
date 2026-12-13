from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator


class BillingProfileRequest(BaseModel):
    country: str = Field(min_length=2, max_length=2)
    name: Optional[str] = Field(default=None, max_length=200)
    address: Optional[dict[str, Any]] = None
    tax_id: Optional[str] = Field(default=None, max_length=64)

    @field_validator("country")
    @classmethod
    def _country(cls, v: str) -> str:
        if not v.isalpha():
            raise ValueError("country must be an ISO 3166-1 alpha-2 code")
        return v.upper()
