"""Partner-facing client queries (partner-design.md 6.1). Every query filters by partner_org_id."""

from datetime import UTC, datetime, timedelta
from typing import Any, Optional

from sqlalchemy import Date, cast, func, select

from api.db.base_client import BaseDBClient
from api.db.models import (
    LedgerEntryModel,
    LedgerGrantModel,
    LedgerTransactionModel,
    OrganizationModel,
    PlanModel,
    SubscriptionModel,
    UserModel,
    WorkflowModel,
)

_MIN = "min"


def _used_minutes_filter(org_col):
    """Wallet debits of usage transactions: the ledger's record of minutes consumed."""
    return (
        LedgerEntryModel.organization_id == org_col,
        LedgerEntryModel.account == "wallet",
        LedgerEntryModel.unit == _MIN,
        LedgerTransactionModel.kind == "usage",
    )


class PartnerClient(BaseDBClient):
    async def list_partner_client_rows(
        self, partner_org_id: int, client_org_id: Optional[int] = None
    ) -> list[dict[str, Any]]:
        """Customer orgs linked to the partner, with owner, agent count, 30-day minutes, trial end."""
        since = datetime.now(UTC) - timedelta(days=30)
        agents = (
            select(func.count())
            .where(
                WorkflowModel.organization_id == OrganizationModel.id,
                WorkflowModel.status != "archived",
            )
            .scalar_subquery()
        )
        used_30d = (
            select(func.coalesce(-func.sum(LedgerEntryModel.amount), 0))
            .join(LedgerTransactionModel, LedgerTransactionModel.id == LedgerEntryModel.txn_id)
            .where(*_used_minutes_filter(OrganizationModel.id), LedgerEntryModel.created_at >= since)
            .scalar_subquery()
        )
        trial_end = (
            select(func.max(LedgerGrantModel.expires_at))
            .where(
                LedgerGrantModel.organization_id == OrganizationModel.id,
                LedgerGrantModel.source == "trial",
            )
            .scalar_subquery()
        )
        q = (
            select(
                OrganizationModel.id,
                OrganizationModel.is_active,
                OrganizationModel.created_at,
                OrganizationModel.partner_linked_at,
                UserModel.id.label("user_id"),
                UserModel.email,
                UserModel.name,
                UserModel.first_name,
                UserModel.last_name,
                agents.label("agent_count"),
                used_30d.label("minutes_used_30d"),
                trial_end.label("trial_ends_at"),
            )
            .outerjoin(UserModel, UserModel.id == OrganizationModel.created_by_user_id)
            .where(
                OrganizationModel.partner_org_id == partner_org_id,
                OrganizationModel.org_type == "customer",
            )
            .order_by(OrganizationModel.id)
        )
        if client_org_id is not None:
            q = q.where(OrganizationModel.id == client_org_id)
        async with self.async_session() as s:
            rows = (await s.execute(q)).all()
        return [dict(r._mapping) for r in rows]

    async def get_partner_client_plan_name(self, client_org_id: int) -> Optional[str]:
        async with self.async_session() as s:
            return (
                await s.execute(
                    select(PlanModel.name)
                    .join(SubscriptionModel, SubscriptionModel.plan_id == PlanModel.id)
                    .where(
                        SubscriptionModel.organization_id == client_org_id,
                        SubscriptionModel.status.in_(("active", "past_due")),
                    )
                )
            ).scalars().first()

    async def get_client_usage_by_day(
        self, client_org_id: int, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Minutes consumed and run (usage txn) counts per UTC day in [start, end), from the ledger."""
        day = cast(func.timezone("UTC", LedgerEntryModel.created_at), Date)
        q = (
            select(
                day.label("day"),
                (-func.sum(LedgerEntryModel.amount)).label("minutes"),
                func.count(func.distinct(LedgerEntryModel.txn_id)).label("runs"),
            )
            .join(LedgerTransactionModel, LedgerTransactionModel.id == LedgerEntryModel.txn_id)
            .where(
                *_used_minutes_filter(client_org_id),
                LedgerEntryModel.created_at >= start,
                LedgerEntryModel.created_at < end,
            )
            .group_by(day)
            .order_by(day)
        )
        async with self.async_session() as s:
            return [dict(r._mapping) for r in (await s.execute(q)).all()]
