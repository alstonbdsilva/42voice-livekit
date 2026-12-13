"""Partner client route schemas (partner-design.md 6.1)."""

from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel


class PartnerClientSummary(BaseModel):
    org_id: int
    user_id: Optional[int]
    name: Optional[str]
    email: Optional[str]
    is_active: bool
    created_at: Optional[datetime]
    billing_status: str  # trialing | active | past_due | read_only
    minutes_available: float
    trial_ends_at: Optional[datetime]
    agent_count: int
    minutes_used_30d: float


class PartnerClientList(BaseModel):
    clients: list[PartnerClientSummary]


class PartnerClientDetail(PartnerClientSummary):
    partner_linked_at: Optional[datetime]
    minutes_held: float
    next_expiry: Optional[datetime]
    plan_name: Optional[str]


class UsageDay(BaseModel):
    date: date
    minutes_used: float
    runs: int


class PartnerClientUsage(BaseModel):
    org_id: int
    start: date  # inclusive
    end: date  # inclusive
    total_minutes_used: float
    total_runs: int
    days: list[UsageDay]
    balance_minutes: float
    next_expiry: Optional[datetime]
    billing_status: str
    plan_name: Optional[str]


class ActAsStart(BaseModel):
    client_org_id: int
    display_name: str
    billing_status: str
    header: str  # header name the UI must send with the client org id
