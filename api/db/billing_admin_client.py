"""DB access for the super-admin billing routes (billing slice 14)."""

from typing import Any, Optional

from sqlalchemy import select

from api.db.base_client import BaseDBClient
from api.db.models import (
    AdminAuditLogModel,
    LedgerGrantModel,
    PaymentModel,
    PlanModel,
    PlanPriceModel,
    PlanSettingModel,
)


class BillingAdminClient(BaseDBClient):
    async def write_admin_audit(self, **fields: Any) -> None:
        async with self.async_session() as s:
            s.add(AdminAuditLogModel(**fields))
            await s.commit()

    async def upsert_billing_setting(self, key: str, value: dict) -> None:
        """`plan_settings` write (the read side is `get_billing_setting`)."""
        async with self.async_session() as s:
            row = await s.get(PlanSettingModel, key)
            if row:
                row.value = value
            else:
                s.add(PlanSettingModel(key=key, value=value))
            await s.commit()

    async def create_plan_row(self, fields: dict[str, Any]) -> int:
        async with self.async_session() as s:
            plan = PlanModel(**fields)
            s.add(plan)
            await s.flush()
            plan_id = plan.id
            await s.commit()
            return plan_id

    async def update_plan_row(self, plan_id: int, fields: dict[str, Any]) -> None:
        async with self.async_session() as s:
            plan = await s.get(PlanModel, plan_id)
            for k, v in fields.items():
                setattr(plan, k, v)
            await s.commit()

    async def get_plan_with_prices(self, plan_id: int) -> Optional[dict[str, Any]]:
        """Plan (active or not) and its active prices."""
        async with self.async_session() as s:
            plan = await s.get(PlanModel, plan_id)
            if plan is None:
                return None
            prices = (
                await s.execute(
                    select(PlanPriceModel)
                    .where(PlanPriceModel.plan_id == plan_id, PlanPriceModel.active.is_(True))
                    .order_by(PlanPriceModel.currency)
                )
            ).scalars().all()
            return {
                **{
                    c: getattr(plan, c)
                    for c in ("id", "name", "description", "minutes", "validity_days",
                              "kind", "interval", "is_active", "sort_order")
                },
                "prices": [
                    {"id": p.id, "currency": p.currency, "amount_minor": p.amount_minor}
                    for p in prices
                ],
            }

    async def list_plan_ids(self) -> list[int]:
        async with self.async_session() as s:
            return list(
                (
                    await s.execute(
                        select(PlanModel.id).order_by(PlanModel.sort_order, PlanModel.id)
                    )
                ).scalars()
            )

    async def list_org_grants(self, organization_id: int) -> list[LedgerGrantModel]:
        async with self.async_session() as s:
            return list(
                (
                    await s.execute(
                        select(LedgerGrantModel)
                        .where(LedgerGrantModel.organization_id == organization_id)
                        .order_by(LedgerGrantModel.id.desc())
                    )
                ).scalars()
            )

    async def list_payments_by_status(self, status: str, limit: int = 100) -> list[PaymentModel]:
        async with self.async_session() as s:
            return list(
                (
                    await s.execute(
                        select(PaymentModel)
                        .where(PaymentModel.status == status)
                        .order_by(PaymentModel.created_at.desc())
                        .limit(limit)
                    )
                ).scalars()
            )
