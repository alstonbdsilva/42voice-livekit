"""Auto top-up DB steps (billing slice 12). The billing_accounts row is the per-org lock."""

from datetime import UTC, datetime, timedelta
from typing import Any, Optional

from sqlalchemy import func, select

from api.db.base_client import BaseDBClient
from api.db.models import (
    BillingAccountModel,
    PaymentMethodModel,
    PaymentModel,
    PlanPriceModel,
)

MAX_FAILURES = 2
# shortcut: a payment stuck `pending` this long (crashed charge call) stops blocking, revisit with the reconcile cron
STALE_PENDING = timedelta(days=1)
_FINAL = ("succeeded", "failed", "expired", "refunded", "needs_review")


class BillingTopupClient(BaseDBClient):
    async def reserve_auto_topup_payment(
        self, organization_id: int, provider: str, livemode: bool
    ) -> dict[str, Any]:
        """Under the org lock: re-check every rule and insert the pending
        `auto_topup` payment. Returns {"skip": reason} or {"payment", "price",
        "customer_id", "provider_pm_id"}. The caller charges AFTER this commits."""
        async with self.async_session() as s:
            acct = (
                await s.execute(
                    select(BillingAccountModel)
                    .where(BillingAccountModel.organization_id == organization_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if acct is None or not acct.auto_topup_enabled or acct.auto_topup_failures >= MAX_FAILURES:
                return {"skip": "off"}
            if not (
                acct.auto_topup_plan_price_id
                and acct.auto_topup_threshold_minutes is not None
                and acct.default_payment_method_id
                and acct.provider_customer_id
            ):
                return {"skip": "incomplete"}
            available = (await self.get_billing_state(organization_id))["available"]
            if available > acct.auto_topup_threshold_minutes:
                return {"skip": "above_threshold"}
            now = datetime.now(UTC)
            in_flight = (
                await s.execute(
                    select(func.count())
                    .select_from(PaymentModel)
                    .where(
                        PaymentModel.organization_id == organization_id,
                        PaymentModel.kind == "auto_topup",
                        (PaymentModel.status == "requires_action")
                        | (
                            (PaymentModel.status == "pending")
                            & (PaymentModel.created_at > now - STALE_PENDING)
                        ),
                    )
                )
            ).scalar_one()
            if in_flight:
                return {"skip": "in_flight"}
            if acct.auto_topup_monthly_cap is not None:
                month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
                used = (
                    await s.execute(
                        select(func.count())
                        .select_from(PaymentModel)
                        .where(
                            PaymentModel.organization_id == organization_id,
                            PaymentModel.kind == "auto_topup",
                            PaymentModel.created_at >= month,
                            PaymentModel.status.notin_(("failed", "expired")),
                        )
                    )
                ).scalar_one()
                if used >= acct.auto_topup_monthly_cap:
                    return {"skip": "cap"}
            price = await s.get(PlanPriceModel, acct.auto_topup_plan_price_id)
            pm = (
                await s.execute(
                    select(PaymentMethodModel).where(
                        PaymentMethodModel.id == acct.default_payment_method_id,
                        PaymentMethodModel.organization_id == organization_id,
                        PaymentMethodModel.status == "active",
                    )
                )
            ).scalar_one_or_none()
            if price is None or not price.active or pm is None:
                return {"skip": "incomplete"}
            payment = PaymentModel(
                organization_id=organization_id,
                provider=provider,
                livemode=livemode,
                kind="auto_topup",
                plan_id=price.plan_id,
                plan_price_id=price.id,
                amount_minor=price.amount_minor,
                currency=price.currency,
            )
            customer_id, provider_pm_id = acct.provider_customer_id, pm.provider_pm_id
            s.add(payment)
            await s.commit()
            await s.refresh(payment)
            await s.refresh(price)
            s.expunge_all()
            return {
                "payment": payment,
                "price": price,
                "customer_id": customer_id,
                "provider_pm_id": provider_pm_id,
            }

    async def record_auto_topup_charge(
        self, organization_id: int, payment_id, status: str, **fields: Any
    ) -> bool:
        """Apply the charge result. `status`: requires_action | failed | pending
        (success is finished by the webhook). Returns True if this call changed
        the payment (a webhook may have got there first: then nothing is bumped twice)."""
        async with self.async_session() as s:
            acct = (
                await s.execute(
                    select(BillingAccountModel)
                    .where(BillingAccountModel.organization_id == organization_id)
                    .with_for_update()
                )
            ).scalar_one()
            p = await s.get(PaymentModel, payment_id)
            if p is None or p.organization_id != organization_id:
                return False
            fields = {k: v for k, v in fields.items() if v is not None}
            if p.status in _FINAL or (p.status == "requires_action" and status == "pending"):
                # a webhook already finished it; only keep a missing reference
                for k in ("provider_invoice_id", "provider_payment_id"):
                    if k in fields and getattr(p, k) is None:
                        setattr(p, k, fields[k])
                await s.commit()
                return False
            for k, v in fields.items():
                setattr(p, k, v)
            if status != "pending":
                p.status = status
            if status == "failed":
                acct.auto_topup_failures += 1
                if acct.auto_topup_failures >= MAX_FAILURES:
                    acct.auto_topup_enabled = False
            await s.commit()
            return status != "pending"
