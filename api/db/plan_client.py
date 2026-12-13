from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, AsyncIterator

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.future import select

from api.constants import ENVIRONMENT
from api.db.base_client import BaseDBClient
from api.db.models import (
    OrganizationModel,
    PaymentModel,
    PlanBlockedCallModel,
    PlanModel,
    PlanPurchaseModel,
    PlanSettingModel,
    PlanUsageModel,
    ProviderRateModel,
    UserModel,
    WorkflowModel,
    WorkflowRunModel,
)
from api.enums import UserRole

ASSUMPTIONS_KEY = "cost_assumptions"
_RATE_FIELDS = (
    "input_usd_per_1m",
    "output_usd_per_1m",
    "usd_per_minute",
    "usd_per_1m_chars",
    "cached_input_usd_per_1m",
    "text_input_usd_per_1m",
    "text_cached_input_usd_per_1m",
    "text_output_usd_per_1m",
)


def _f(value: Any) -> float | None:
    return float(value) if value is not None else None


def rate_to_dict(r: ProviderRateModel) -> dict[str, Any]:
    return {
        "id": r.id,
        "service_type": r.service_type,
        "provider": r.provider,
        "model": r.model,
        "input_usd_per_1m": _f(r.input_usd_per_1m),
        "output_usd_per_1m": _f(r.output_usd_per_1m),
        "usd_per_minute": _f(r.usd_per_minute),
        "usd_per_1m_chars": _f(r.usd_per_1m_chars),
        "cached_input_usd_per_1m": _f(r.cached_input_usd_per_1m),
        "text_input_usd_per_1m": _f(r.text_input_usd_per_1m),
        "text_cached_input_usd_per_1m": _f(r.text_cached_input_usd_per_1m),
        "text_output_usd_per_1m": _f(r.text_output_usd_per_1m),
        "notes": r.notes,
        "verified": bool(r.verified),
        "source_url": r.source_url,
    }


def plan_to_dict(p: PlanModel) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "minutes": p.minutes,
        "validity_days": p.validity_days,
        "price_usd_cents": p.price_usd_cents,
        "price_usd": p.price_usd_cents / 100,
        "price_per_minute_usd": (p.price_usd_cents / 100) / p.minutes if p.minutes else 0,
        "cost_per_minute_usd": _f(p.cost_per_minute_usd),
        "markup_percent": _f(p.markup_percent),
        "stack": p.stack,
        "is_active": bool(p.is_active),
        "sort_order": p.sort_order,
    }


def purchase_to_dict(p: PlanPurchaseModel) -> dict[str, Any]:
    return {
        "id": p.id,
        "organization_id": p.organization_id,
        "plan_id": p.plan_id,
        "plan_name": p.plan_name,
        "minutes": float(p.minutes),
        "minutes_remaining": float(p.minutes_remaining),
        "price_usd_cents": p.price_usd_cents,
        "price_usd": p.price_usd_cents / 100,
        "status": p.status,
        "invoice_number": p.invoice_number,
        "amount_paid_cents": p.amount_paid_cents if p.amount_paid_cents is not None else p.price_usd_cents,
        "amount_paid_usd": (p.amount_paid_cents if p.amount_paid_cents is not None else p.price_usd_cents) / 100,
        "currency": p.currency or "usd",
        "validity_days": p.validity_days,
        "customer_name": p.customer_name,
        "customer_email": p.customer_email,
        "customer_address": p.customer_address,
        "payment_method": p.payment_method,
        "payment_reference": p.stripe_payment_intent,
        "receipt_url": p.receipt_url,
        "paid_at": p.paid_at,
        "expires_at": p.expires_at,
        "created_at": p.created_at,
    }


_DETAIL_FIELDS = (
    "customer_name",
    "customer_email",
    "customer_address",
    "payment_method",
    "receipt_url",
    "amount_paid_cents",
    "currency",
)


def _apply_details(row: PlanPurchaseModel, details: dict[str, Any] | None) -> None:
    for key in _DETAIL_FIELDS:
        value = (details or {}).get(key)
        if value not in (None, ""):
            setattr(row, key, value)


# Repeats of the same refused call within this window share one notification.
_BLOCKED_GROUP_MINUTES = 10


class PlanClient(BaseDBClient):
    """Plans, the provider rate card and the per-organization minutes wallet."""

    # ---------------------------------------------------------------- rate card
    async def list_provider_rates(self) -> list[dict[str, Any]]:
        async with self.async_session() as session:
            rows = (
                await session.execute(
                    select(ProviderRateModel).order_by(
                        ProviderRateModel.service_type,
                        ProviderRateModel.provider,
                        ProviderRateModel.model,
                    )
                )
            ).scalars()
            return [rate_to_dict(r) for r in rows]

    async def upsert_provider_rate(self, data: dict[str, Any]) -> dict[str, Any]:
        async with self.async_session() as session:
            row = (
                await session.execute(
                    select(ProviderRateModel).where(
                        ProviderRateModel.service_type == data["service_type"],
                        ProviderRateModel.provider == data["provider"],
                        ProviderRateModel.model == data["model"],
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = ProviderRateModel(
                    service_type=data["service_type"],
                    provider=data["provider"],
                    model=data["model"],
                )
                session.add(row)
            for name in _RATE_FIELDS:
                setattr(row, name, data.get(name))
            row.notes = data.get("notes")
            row.source_url = data.get("source_url")
            # A hand-edited price is no longer "read from the provider's page".
            row.verified = bool(data.get("verified", False))
            await session.commit()
            await session.refresh(row)
            return rate_to_dict(row)

    async def delete_provider_rate(self, rate_id: int) -> bool:
        async with self.async_session() as session:
            row = await session.get(ProviderRateModel, rate_id)
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    # ----------------------------------------------------------------- settings
    async def get_cost_assumptions(self) -> dict[str, Any]:
        async with self.async_session() as session:
            row = await session.get(PlanSettingModel, ASSUMPTIONS_KEY)
            return dict(row.value) if row and row.value else {}

    async def set_cost_assumptions(self, value: dict[str, Any]) -> dict[str, Any]:
        async with self.async_session() as session:
            row = await session.get(PlanSettingModel, ASSUMPTIONS_KEY)
            if row is None:
                row = PlanSettingModel(key=ASSUMPTIONS_KEY, value=value)
                session.add(row)
            else:
                row.value = value
            await session.commit()
            return dict(value)

    # -------------------------------------------------------------------- plans
    async def list_plans(self, include_inactive: bool = False) -> list[dict[str, Any]]:
        async with self.async_session() as session:
            query = select(PlanModel).order_by(PlanModel.sort_order, PlanModel.id)
            if not include_inactive:
                query = query.where(PlanModel.is_active.is_(True))
            return [plan_to_dict(p) for p in (await session.execute(query)).scalars()]

    async def get_plan(self, plan_id: int) -> dict[str, Any] | None:
        async with self.async_session() as session:
            row = await session.get(PlanModel, plan_id)
            return plan_to_dict(row) if row else None

    async def create_plan(self, data: dict[str, Any], user_id: int | None) -> dict[str, Any]:
        async with self.async_session() as session:
            row = PlanModel(created_by_user_id=user_id, **data)
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return plan_to_dict(row)

    async def update_plan(self, plan_id: int, data: dict[str, Any]) -> dict[str, Any] | None:
        async with self.async_session() as session:
            row = await session.get(PlanModel, plan_id)
            if row is None:
                return None
            for key, value in data.items():
                setattr(row, key, value)
            await session.commit()
            await session.refresh(row)
            return plan_to_dict(row)

    async def delete_plan(self, plan_id: int) -> str | None:
        """Delete an unsold plan, or just hide one that already has buyers.

        Returns ``"deleted"``, ``"deactivated"`` or ``None`` when it does not exist.
        """
        async with self.async_session() as session:
            row = await session.get(PlanModel, plan_id)
            if row is None:
                return None
            sold = (
                await session.execute(
                    select(func.count(PlanPurchaseModel.id)).where(
                        PlanPurchaseModel.plan_id == plan_id
                    )
                )
            ).scalar_one()
            if sold:
                row.is_active = False
                await session.commit()
                return "deactivated"
            await session.delete(row)
            await session.commit()
            return "deleted"

    # ---------------------------------------------------------------- purchases
    async def create_pending_purchase(
        self,
        *,
        organization_id: int,
        user_id: int | None,
        plan: dict[str, Any],
        stripe_session_id: str,
        customer_name: str | None = None,
        customer_email: str | None = None,
    ) -> dict[str, Any]:
        async with self.async_session() as session:
            row = PlanPurchaseModel(
                organization_id=organization_id,
                user_id=user_id,
                plan_id=plan["id"],
                plan_name=plan["name"],
                minutes=Decimal(plan["minutes"]),
                minutes_remaining=Decimal(0),
                validity_days=plan["validity_days"],
                price_usd_cents=plan["price_usd_cents"],
                status="pending",
                stripe_session_id=stripe_session_id,
                customer_name=customer_name,
                customer_email=customer_email,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return purchase_to_dict(row)

    async def mark_purchase_paid(
        self,
        stripe_session_id: str,
        payment_intent: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, bool]:
        """Credit the minutes once. Returns ``(purchase, newly_paid)``.

        Stripe can deliver the same event several times, and the buyer's return
        visit also confirms the payment, so this is idempotent: only the first
        call changes anything.
        """
        async with self.async_session() as session:
            row = (
                await session.execute(
                    select(PlanPurchaseModel)
                    .where(PlanPurchaseModel.stripe_session_id == stripe_session_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                return None, False
            if row.status == "paid":
                return purchase_to_dict(row), False
            now = datetime.now(UTC)
            row.status = "paid"
            row.paid_at = now
            row.expires_at = now + timedelta(days=row.validity_days)
            row.minutes_remaining = row.minutes
            if payment_intent:
                row.stripe_payment_intent = payment_intent
            row.invoice_number = f"INV-{now.year}-{row.id:06d}"
            row.amount_paid_cents = row.price_usd_cents
            _apply_details(row, details)
            await session.commit()
            await session.refresh(row)
            return purchase_to_dict(row), True

    async def update_purchase_details(
        self, stripe_session_id: str, details: dict[str, Any]
    ) -> None:
        """Fill in what Stripe tells us after payment (card, receipt, payer)."""
        async with self.async_session() as session:
            row = (
                await session.execute(
                    select(PlanPurchaseModel).where(
                        PlanPurchaseModel.stripe_session_id == stripe_session_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                return
            _apply_details(row, details)
            await session.commit()

    async def get_purchase(self, purchase_id: int) -> dict[str, Any] | None:
        async with self.async_session() as session:
            row = await session.get(PlanPurchaseModel, purchase_id)
            return purchase_to_dict(row) if row else None

    async def get_purchase_by_session(
        self, stripe_session_id: str
    ) -> dict[str, Any] | None:
        async with self.async_session() as session:
            row = (
                await session.execute(
                    select(PlanPurchaseModel).where(
                        PlanPurchaseModel.stripe_session_id == stripe_session_id
                    )
                )
            ).scalar_one_or_none()
            return purchase_to_dict(row) if row else None

    async def list_purchases(
        self, organization_id: int | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        async with self.async_session() as session:
            query = (
                select(PlanPurchaseModel, OrganizationModel.provider_id)
                .join(OrganizationModel, OrganizationModel.id == PlanPurchaseModel.organization_id)
                .where(PlanPurchaseModel.status == "paid")
                .order_by(PlanPurchaseModel.paid_at.desc())
                .limit(limit)
            )
            if organization_id is not None:
                query = query.where(PlanPurchaseModel.organization_id == organization_id)
            rows = (await session.execute(query)).all()
            out = []
            for purchase, provider_id in rows:
                item = purchase_to_dict(purchase)
                item["organization_id"] = purchase.organization_id
                item["organization_provider_id"] = provider_id
                out.append(item)
            return out

    # ------------------------------------------------------------------- wallet
    async def get_wallet(self, organization_id: int) -> dict[str, Any]:
        """Minutes this organization can still use, from unexpired paid plans."""
        now = datetime.now(UTC)
        async with self.async_session() as session:
            ever_bought = (
                await session.execute(
                    select(func.count(PlanPurchaseModel.id)).where(
                        PlanPurchaseModel.organization_id == organization_id,
                        PlanPurchaseModel.status == "paid",
                    )
                )
            ).scalar_one()
            active = (
                (
                    await session.execute(
                        select(PlanPurchaseModel)
                        .where(
                            PlanPurchaseModel.organization_id == organization_id,
                            PlanPurchaseModel.status == "paid",
                            PlanPurchaseModel.expires_at > now,
                            PlanPurchaseModel.minutes_remaining > 0,
                        )
                        .order_by(PlanPurchaseModel.expires_at)
                    )
                )
                .scalars()
                .all()
            )
            return {
                "has_purchased": ever_bought > 0,
                "minutes_remaining": float(sum(p.minutes_remaining for p in active)),
                "next_expiry": active[0].expires_at if active else None,
                "active_purchases": [purchase_to_dict(p) for p in active],
            }

    async def deduct_usage(
        self, organization_id: int, workflow_run_id: int, minutes: float
    ) -> float:
        """Take a finished call's minutes from the plans that expire first.

        One row per run makes this safe to repeat. A call that is longer than
        what is left only takes what is left. Returns the minutes deducted.
        """
        if minutes <= 0:
            return 0.0
        now = datetime.now(UTC)
        async with self.async_session() as session:
            try:
                session.add(
                    PlanUsageModel(
                        organization_id=organization_id,
                        workflow_run_id=workflow_run_id,
                        minutes=Decimal(str(round(minutes, 3))),
                    )
                )
                await session.flush()
            except IntegrityError:
                await session.rollback()
                return 0.0

            purchases = (
                (
                    await session.execute(
                        select(PlanPurchaseModel)
                        .where(
                            PlanPurchaseModel.organization_id == organization_id,
                            PlanPurchaseModel.status == "paid",
                            PlanPurchaseModel.expires_at > now,
                            PlanPurchaseModel.minutes_remaining > 0,
                        )
                        .order_by(PlanPurchaseModel.expires_at)
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            left = Decimal(str(round(minutes, 3)))
            taken = Decimal(0)
            for purchase in purchases:
                if left <= 0:
                    break
                step = min(purchase.minutes_remaining, left)
                purchase.minutes_remaining -= step
                left -= step
                taken += step
            await session.commit()
            return float(taken)

    # ------------------------------------------------------------ blocked calls
    async def record_blocked_call(
        self,
        *,
        organization_id: int,
        agent_owner_id: int | None,
        workflow_id: int | None,
        workflow_name: str | None,
        channel: str,
        phone_number: str | None,
        reason: str,
    ) -> None:
        now = datetime.now(UTC)
        async with self.async_session() as session:
            row = (
                await session.execute(
                    select(PlanBlockedCallModel)
                    .where(
                        PlanBlockedCallModel.organization_id == organization_id,
                        PlanBlockedCallModel.workflow_id == workflow_id,
                        PlanBlockedCallModel.channel == channel,
                        PlanBlockedCallModel.phone_number == phone_number,
                        PlanBlockedCallModel.last_at
                        > now - timedelta(minutes=_BLOCKED_GROUP_MINUTES),
                    )
                    .order_by(PlanBlockedCallModel.last_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if row is None:
                session.add(
                    PlanBlockedCallModel(
                        organization_id=organization_id,
                        agent_owner_id=agent_owner_id,
                        workflow_id=workflow_id,
                        workflow_name=(workflow_name or "")[:255] or None,
                        channel=channel,
                        phone_number=phone_number,
                        reason=reason[:255],
                        count=1,
                        last_at=now,
                    )
                )
            else:
                row.count += 1
                row.last_at = now
                row.reason = reason[:255]
            await session.commit()

    async def list_blocked_calls(
        self,
        organization_id: int,
        *,
        agent_owner_id: int | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        async with self.async_session() as session:
            query = (
                select(PlanBlockedCallModel)
                .where(PlanBlockedCallModel.organization_id == organization_id)
                .order_by(PlanBlockedCallModel.last_at.desc())
                .limit(limit)
            )
            if agent_owner_id is not None:
                query = query.where(
                    PlanBlockedCallModel.agent_owner_id == agent_owner_id
                )
            rows = (await session.execute(query)).scalars()
            return [
                {
                    "id": r.id,
                    "workflow_id": r.workflow_id,
                    "workflow_name": r.workflow_name,
                    "channel": r.channel,
                    "phone_number": r.phone_number,
                    "reason": r.reason,
                    "count": r.count,
                    "last_at": r.last_at,
                }
                for r in rows
            ]

    # ------------------------------------------------------------------ finance
    # Platform-wide figures for the super admin only: deliberately not scoped to
    # one organization.
    async def finance_sales(self, since: datetime) -> list[dict[str, Any]]:
        async with self.async_session() as session:
            rows = (
                await session.execute(
                    select(PlanPurchaseModel).where(
                        PlanPurchaseModel.status == "paid",
                        PlanPurchaseModel.paid_at >= since,
                    )
                )
            ).scalars()
            return [
                {
                    "organization_id": p.organization_id,
                    "plan_name": p.plan_name,
                    "paid_at": p.paid_at,
                    "amount_cents": p.amount_paid_cents
                    if p.amount_paid_cents is not None
                    else p.price_usd_cents,
                    "currency": "USD",
                }
                for p in rows
            ] + await self._finance_payment_sales(session, since)

    @staticmethod
    async def _finance_payment_sales(session, since: datetime) -> list[dict[str, Any]]:
        """Ledger-era sales (`payments`), net of refunds, in each payment's own
        currency (minor units; the key stays `amount_cents` for the summary).
        Test-mode gateway payments count only outside production."""
        query = (
            select(PaymentModel, PlanModel.name)
            .join(PlanModel, PlanModel.id == PaymentModel.plan_id, isouter=True)
            .where(
                PaymentModel.status.in_(("succeeded", "refunded")),
                PaymentModel.kind != "setup",
                PaymentModel.amount_minor > 0,
                PaymentModel.paid_at >= since,
            )
        )
        if ENVIRONMENT not in ("local", "test", "development"):
            query = query.where(PaymentModel.livemode.is_(True))
        return [
            {
                "organization_id": p.organization_id,
                "plan_name": name or p.kind,
                "paid_at": p.paid_at,
                "amount_cents": max(p.amount_minor - (p.refunded_minor or 0), 0),
                "currency": (p.currency or "USD").upper(),
            }
            for p, name in (await session.execute(query)).all()
        ]

    async def finance_runs(self, since: datetime) -> AsyncIterator[dict[str, Any]]:
        """The usage of every run since ``since``, streamed in batches."""
        context = WorkflowRunModel.initial_context
        query = (
            select(
                WorkflowModel.organization_id,
                WorkflowRunModel.created_at,
                WorkflowRunModel.mode,
                WorkflowRunModel.call_type,
                WorkflowRunModel.usage_info,
                context["runtime_configuration"].label("runtime_configuration"),
                context["phone_number"].as_string().label("phone_number"),
                context["caller_number"].as_string().label("caller_number"),
                context["called_number"].as_string().label("called_number"),
            )
            .join(WorkflowModel, WorkflowModel.id == WorkflowRunModel.workflow_id)
            .where(
                WorkflowRunModel.created_at >= since,
                WorkflowModel.organization_id.is_not(None),
            )
            .execution_options(yield_per=1000)
        )
        async with self.async_session() as session:
            result = await session.stream(query)
            async for row in result:
                if row.usage_info:
                    yield dict(row._mapping)

    async def finance_minutes(self, since: datetime) -> dict[str, float]:
        """Plan minutes sold and used since ``since``, and still unused today."""
        now = datetime.now(UTC)
        async with self.async_session() as session:

            async def total(column, *where) -> float:
                query = select(func.coalesce(func.sum(column), 0)).where(*where)
                return float((await session.execute(query)).scalar_one())

            paid = PlanPurchaseModel.status == "paid"
            return {
                "sold": await total(
                    PlanPurchaseModel.minutes, paid, PlanPurchaseModel.paid_at >= since
                ),
                "used": await total(
                    PlanUsageModel.minutes, PlanUsageModel.created_at >= since
                ),
                "unused": await total(
                    PlanPurchaseModel.minutes_remaining,
                    paid,
                    PlanPurchaseModel.expires_at > now,
                ),
            }

    async def finance_organization_names(
        self, organization_ids: list[int]
    ) -> dict[int, str]:
        """Organizations are known by their partner admin."""
        if not organization_ids:
            return {}
        async with self.async_session() as session:
            rows = (
                await session.execute(
                    select(UserModel)
                    .where(UserModel.selected_organization_id.in_(organization_ids))
                    # The partner admin names the organization, else its oldest account.
                    .order_by(
                        (UserModel.role != UserRole.PARTNER_ADMIN.value), UserModel.id
                    )
                )
            ).scalars()
            names: dict[int, str] = {}
            for user in rows:
                label = user.name or user.email
                if label:
                    names.setdefault(user.selected_organization_id, label)
            return names

    async def finance_recent_purchases(self, limit: int = 20) -> list[dict[str, Any]]:
        """Latest checkouts, paid or not."""
        async with self.async_session() as session:
            rows = (
                await session.execute(
                    select(PlanPurchaseModel)
                    .order_by(
                        func.coalesce(
                            PlanPurchaseModel.paid_at, PlanPurchaseModel.created_at
                        ).desc()
                    )
                    .limit(limit)
                )
            ).scalars()
            return [purchase_to_dict(p) for p in rows]
