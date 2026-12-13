from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import func, null, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from api.db.base_client import BaseDBClient
from api.db.outbox import add_outbox_event
from api.db.models import (
    BillingAccountModel,
    PaymentMethodModel,
    PaymentModel,
    PlanModel,
    PlanPriceModel,
    PlanSettingModel,
    ProviderWebhookEventModel,
    SubscriptionModel,
    TrialGrantModel,
)

LIVE_SUBSCRIPTION_STATUSES = ("active", "past_due")

_ACCOUNT_FIELDS = {
    "entity", "country", "currency", "bound_at", "provider_customer_id", "livemode",
    "billing_name", "billing_address", "tax_id", "status", "status_changed_at",
    "trial_ends_at", "trial_denied_reason", "auto_topup_enabled",
    "auto_topup_threshold_minutes", "auto_topup_plan_price_id",
    "auto_topup_monthly_cap", "auto_topup_failures", "region_flag", "ledger_since",
}  # default_payment_method_id has its own setter (it must belong to the org)
_PAYMENT_FIELDS = {
    "user_id", "kind", "plan_id", "plan_price_id", "subscription_id", "amount_minor",
    "tax_minor", "currency", "status", "provider_checkout_id", "provider_payment_id",
    "provider_invoice_id", "invoice_number", "invoice_url", "receipt_url",
    "payment_method_summary", "failure_code", "refunded_minor", "paid_at", "livemode",
    "provider",
}
_SUBSCRIPTION_FIELDS = {
    "plan_id", "plan_price_id", "status", "current_period_start", "current_period_end",
    "cancel_at_period_end", "canceled_at", "last_event_at", "livemode", "provider",
}
_PM_FIELDS = {
    "livemode", "type", "brand", "last4", "exp_month", "exp_year", "fingerprint",
    "country", "status",
}


def _only(fields: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
    bad = set(fields) - allowed
    if bad:
        raise ValueError(f"fields not updatable here: {sorted(bad)}")
    return fields


class BillingClient(BaseDBClient):
    """Billing CRUD: account profile, plan_prices, payments, subscriptions,
    payment methods, trial grants, webhook event store (billing-design.md s2, s6).

    Rows with an organization_id are always read/written with it in the WHERE.
    The few `*_unscoped` / provider-id lookups exist for webhooks, which only
    know provider ids; the caller then uses the row's organization_id.
    Ledger tables (grants, entries, reservations) belong to BillingLedgerClient.
    """

    # ------------------------------------------------------------ account
    async def get_billing_account(
        self, organization_id: int
    ) -> Optional[BillingAccountModel]:
        async with self.async_session() as session:
            return (
                await session.execute(
                    select(BillingAccountModel).where(
                        BillingAccountModel.organization_id == organization_id
                    )
                )
            ).scalars().first()

    async def update_billing_account(
        self, organization_id: int, **fields: Any
    ) -> BillingAccountModel:
        """Update profile/status/auto-top-up columns; creates the row if absent.

        Not for balance changes (those go through the ledger client's lock).
        """
        _only(fields, _ACCOUNT_FIELDS)
        async with self.async_session() as session:
            await session.execute(
                insert(BillingAccountModel)
                .values(organization_id=organization_id)
                .on_conflict_do_nothing(index_elements=["organization_id"])
            )
            if fields:
                await session.execute(
                    update(BillingAccountModel)
                    .where(BillingAccountModel.organization_id == organization_id)
                    .values(**fields, updated_at=func.now())
                )
            await session.commit()
            return (
                await session.execute(
                    select(BillingAccountModel).where(
                        BillingAccountModel.organization_id == organization_id
                    )
                )
            ).scalars().one()

    # ----------------------------------------------------------- settings
    async def get_billing_setting(self, key: str) -> Optional[dict[str, Any]]:
        """Read-only `plan_settings` value (e.g. `billing.regions`); None if unset."""
        async with self.async_session() as session:
            row = await session.get(PlanSettingModel, key)
            return dict(row.value) if row and row.value else None

    async def list_billing_account_statuses(
        self, after_org_id: int = 0, limit: int = 500
    ) -> list[tuple[int, str]]:
        """(organization_id, cached status) pages by id, for the status-sync cron."""
        async with self.async_session() as session:
            rows = await session.execute(
                select(BillingAccountModel.organization_id, BillingAccountModel.status)
                .where(BillingAccountModel.organization_id > after_org_id)
                .order_by(BillingAccountModel.organization_id)
                .limit(limit)
            )
            return [(r[0], r[1]) for r in rows.all()]

    async def list_trial_window_accounts(
        self, after: datetime, before: datetime
    ) -> list[tuple[int, str, datetime]]:
        """(org_id, status, trial_ends_at) with trial_ends_at in (after, before]."""
        async with self.async_session() as session:
            rows = await session.execute(
                select(
                    BillingAccountModel.organization_id,
                    BillingAccountModel.status,
                    BillingAccountModel.trial_ends_at,
                ).where(
                    BillingAccountModel.trial_ends_at > after,
                    BillingAccountModel.trial_ends_at <= before,
                )
            )
            return [tuple(r) for r in rows.all()]

    # -------------------------------------------------------- plan prices
    async def get_plan_price(self, plan_price_id: int) -> Optional[PlanPriceModel]:
        """Plan prices are global (not org-scoped)."""
        async with self.async_session() as session:
            return await session.get(PlanPriceModel, plan_price_id)

    async def get_active_plan_price(
        self, plan_id: int, currency: str
    ) -> Optional[PlanPriceModel]:
        async with self.async_session() as session:
            return (
                await session.execute(
                    select(PlanPriceModel).where(
                        PlanPriceModel.plan_id == plan_id,
                        PlanPriceModel.currency == currency.upper(),
                        PlanPriceModel.active.is_(True),
                    )
                )
            ).scalars().first()

    async def list_active_plan_prices(
        self, currency: Optional[str] = None, plan_id: Optional[int] = None
    ) -> list[tuple[PlanModel, PlanPriceModel]]:
        """(plan, price) pairs for active plans with an active price, in the
        plan sort order. `currency=None` returns every currency."""
        stmt = (
            select(PlanModel, PlanPriceModel)
            .join(PlanPriceModel, PlanPriceModel.plan_id == PlanModel.id)
            .where(PlanModel.is_active.is_(True), PlanPriceModel.active.is_(True))
            .order_by(PlanModel.sort_order, PlanModel.id, PlanPriceModel.currency)
        )
        if currency:
            stmt = stmt.where(PlanPriceModel.currency == currency.upper())
        if plan_id is not None:
            stmt = stmt.where(PlanModel.id == plan_id)
        async with self.async_session() as session:
            return [tuple(r) for r in (await session.execute(stmt)).all()]

    async def set_plan_prices(
        self, plan_id: int, prices: list[dict[str, Any]]
    ) -> list[PlanPriceModel]:
        """Make `prices` ([{currency, amount_minor}]) the plan's active set.

        Unchanged amount: row kept. Changed amount: old row deactivated, new
        row inserted (existing subscribers keep the price they bought).
        Currency absent from the list: deactivated. One transaction.
        """
        wanted = {}
        for p in prices:
            cur, amt = str(p["currency"]).upper(), int(p["amount_minor"])
            if len(cur) != 3 or amt < 0:
                raise ValueError(f"invalid price {p!r}")
            wanted[cur] = amt
        async with self.async_session() as session:
            active = (
                await session.execute(
                    select(PlanPriceModel)
                    .where(
                        PlanPriceModel.plan_id == plan_id,
                        PlanPriceModel.active.is_(True),
                    )
                    .with_for_update()
                )
            ).scalars().all()
            keep = set()
            for row in active:
                if wanted.get(row.currency) == row.amount_minor:
                    keep.add(row.currency)
                else:
                    row.active = False
            await session.flush()  # free the partial-unique slot before inserting
            for cur, amt in wanted.items():
                if cur not in keep:
                    session.add(
                        PlanPriceModel(
                            plan_id=plan_id, currency=cur, amount_minor=amt, active=True
                        )
                    )
            await session.commit()
            return list(
                (
                    await session.execute(
                        select(PlanPriceModel)
                        .where(
                            PlanPriceModel.plan_id == plan_id,
                            PlanPriceModel.active.is_(True),
                        )
                        .order_by(PlanPriceModel.currency)
                    )
                ).scalars()
            )

    async def set_plan_price_provider_ref(
        self, plan_price_id: int, provider_price_id: Optional[str], livemode: Optional[bool]
    ) -> None:
        async with self.async_session() as session:
            await session.execute(
                update(PlanPriceModel)
                .where(PlanPriceModel.id == plan_price_id)
                .values(provider_price_id=provider_price_id, provider_livemode=livemode)
            )
            await session.commit()

    # ----------------------------------------------------------- payments
    async def create_payment(self, organization_id: int, **fields: Any) -> PaymentModel:
        """Insert an order/payment row. Required: provider, livemode, kind,
        amount_minor, currency. `id` may be passed (else a UUID is generated)."""
        _only(fields, _PAYMENT_FIELDS | {"id"})
        async with self.async_session() as session:
            row = PaymentModel(organization_id=organization_id, **fields)
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return row

    async def get_payment(
        self, organization_id: int, payment_id
    ) -> Optional[PaymentModel]:
        async with self.async_session() as session:
            return (
                await session.execute(
                    select(PaymentModel).where(
                        PaymentModel.organization_id == organization_id,
                        PaymentModel.id == payment_id,
                    )
                )
            ).scalars().first()

    async def get_payment_unscoped(self, payment_id) -> Optional[PaymentModel]:
        """Webhook path only: the order id came from gateway metadata."""
        async with self.async_session() as session:
            return await session.get(PaymentModel, payment_id)

    async def get_payment_by_provider_ref(
        self,
        provider: str,
        *,
        checkout_id: Optional[str] = None,
        payment_id: Optional[str] = None,
        invoice_id: Optional[str] = None,
    ) -> Optional[PaymentModel]:
        """Webhook path only. Matches on any given provider reference."""
        refs = [
            (PaymentModel.provider_checkout_id, checkout_id),
            (PaymentModel.provider_payment_id, payment_id),
            (PaymentModel.provider_invoice_id, invoice_id),
        ]
        conds = [col == val for col, val in refs if val]
        if not conds:
            return None
        async with self.async_session() as session:
            return (
                await session.execute(
                    select(PaymentModel)
                    .where(PaymentModel.provider == provider, or_(*conds))
                    .order_by(PaymentModel.created_at.desc())
                )
            ).scalars().first()

    async def update_payment(
        self, organization_id: int, payment_id, **fields: Any
    ) -> Optional[PaymentModel]:
        _only(fields, _PAYMENT_FIELDS)
        async with self.async_session() as session:
            if fields:
                await session.execute(
                    update(PaymentModel)
                    .where(
                        PaymentModel.organization_id == organization_id,
                        PaymentModel.id == payment_id,
                    )
                    .values(**fields)
                )
                await session.commit()
            return (
                await session.execute(
                    select(PaymentModel).where(
                        PaymentModel.organization_id == organization_id,
                        PaymentModel.id == payment_id,
                    )
                )
            ).scalars().first()

    async def list_payments(
        self,
        organization_id: int,
        *,
        statuses: Optional[list[str]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PaymentModel]:
        stmt = (
            select(PaymentModel)
            .where(PaymentModel.organization_id == organization_id)
            .order_by(PaymentModel.created_at.desc(), PaymentModel.id)
            .limit(limit)
            .offset(offset)
        )
        if statuses:
            stmt = stmt.where(PaymentModel.status.in_(statuses))
        async with self.async_session() as session:
            return list((await session.execute(stmt)).scalars())

    # ------------------------------------------------------ subscriptions
    async def get_live_subscription(
        self, organization_id: int
    ) -> Optional[SubscriptionModel]:
        """The org's active/past_due subscription (at most one by constraint)."""
        async with self.async_session() as session:
            return (
                await session.execute(
                    select(SubscriptionModel).where(
                        SubscriptionModel.organization_id == organization_id,
                        SubscriptionModel.status.in_(LIVE_SUBSCRIPTION_STATUSES),
                    )
                )
            ).scalars().first()

    async def get_latest_subscription(
        self, organization_id: int
    ) -> Optional[SubscriptionModel]:
        async with self.async_session() as session:
            return (
                await session.execute(
                    select(SubscriptionModel)
                    .where(SubscriptionModel.organization_id == organization_id)
                    .order_by(SubscriptionModel.created_at.desc(), SubscriptionModel.id.desc())
                )
            ).scalars().first()

    async def get_subscription_by_provider_id(
        self, provider_subscription_id: str
    ) -> Optional[SubscriptionModel]:
        """Webhook path only (provider id is globally unique)."""
        async with self.async_session() as session:
            return (
                await session.execute(
                    select(SubscriptionModel).where(
                        SubscriptionModel.provider_subscription_id
                        == provider_subscription_id
                    )
                )
            ).scalars().first()

    async def upsert_subscription(
        self, organization_id: int, provider_subscription_id: str, **fields: Any
    ) -> SubscriptionModel:
        """Insert or update by provider_subscription_id. Required on insert:
        plan_id, plan_price_id, provider, livemode, status. Raises ValueError if
        that provider id already belongs to another org. A second live
        subscription for the org raises IntegrityError (partial unique index).
        A concurrent first insert of the same provider id raises IntegrityError
        (webhook retry handles it). No stale-event ordering here: slice 8 compares last_event_at first."""
        _only(fields, _SUBSCRIPTION_FIELDS)
        async with self.async_session() as session:
            row = (
                await session.execute(
                    select(SubscriptionModel).where(
                        SubscriptionModel.provider_subscription_id
                        == provider_subscription_id
                    )
                )
            ).scalars().first()
            if row is None:
                row = SubscriptionModel(
                    organization_id=organization_id,
                    provider_subscription_id=provider_subscription_id,
                    **fields,
                )
                session.add(row)
            elif row.organization_id != organization_id:
                raise ValueError("provider_subscription_id belongs to another organization")
            else:
                for k, v in fields.items():
                    setattr(row, k, v)
            await session.commit()
            await session.refresh(row)
            return row

    async def update_subscription(
        self, organization_id: int, subscription_id: int, **fields: Any
    ) -> Optional[SubscriptionModel]:
        _only(fields, _SUBSCRIPTION_FIELDS)
        async with self.async_session() as session:
            if fields:
                await session.execute(
                    update(SubscriptionModel)
                    .where(
                        SubscriptionModel.organization_id == organization_id,
                        SubscriptionModel.id == subscription_id,
                    )
                    .values(**fields)
                )
                await session.commit()
            return (
                await session.execute(
                    select(SubscriptionModel).where(
                        SubscriptionModel.organization_id == organization_id,
                        SubscriptionModel.id == subscription_id,
                    )
                )
            ).scalars().first()

    # ----------------------------------------------------- payment methods
    async def list_payment_methods(
        self, organization_id: int, include_detached: bool = False
    ) -> list[PaymentMethodModel]:
        stmt = (
            select(PaymentMethodModel)
            .where(PaymentMethodModel.organization_id == organization_id)
            .order_by(PaymentMethodModel.id)
        )
        if not include_detached:
            stmt = stmt.where(PaymentMethodModel.status == "active")
        async with self.async_session() as session:
            return list((await session.execute(stmt)).scalars())

    async def get_payment_method(
        self, organization_id: int, payment_method_id: int
    ) -> Optional[PaymentMethodModel]:
        async with self.async_session() as session:
            return (
                await session.execute(
                    select(PaymentMethodModel).where(
                        PaymentMethodModel.organization_id == organization_id,
                        PaymentMethodModel.id == payment_method_id,
                    )
                )
            ).scalars().first()

    async def upsert_payment_method(
        self, organization_id: int, provider: str, provider_pm_id: str, **fields: Any
    ) -> PaymentMethodModel:
        """Insert or refresh display data. Required on insert: livemode, type.
        Raises ValueError if (provider, provider_pm_id) belongs to another org."""
        _only(fields, _PM_FIELDS)
        async with self.async_session() as session:
            row = (
                await session.execute(
                    select(PaymentMethodModel).where(
                        PaymentMethodModel.provider == provider,
                        PaymentMethodModel.provider_pm_id == provider_pm_id,
                    )
                )
            ).scalars().first()
            if row is None:
                row = PaymentMethodModel(
                    organization_id=organization_id,
                    provider=provider,
                    provider_pm_id=provider_pm_id,
                    **fields,
                )
                session.add(row)
            elif row.organization_id != organization_id:
                raise ValueError("payment method belongs to another organization")
            else:
                for k, v in fields.items():
                    setattr(row, k, v)
            await session.commit()
            await session.refresh(row)
            return row

    async def set_default_payment_method(
        self, organization_id: int, payment_method_id: int
    ) -> bool:
        """False (nothing changed) if the method is not an active one of this org."""
        async with self.async_session() as session:
            pm = (
                await session.execute(
                    select(PaymentMethodModel.id).where(
                        PaymentMethodModel.organization_id == organization_id,
                        PaymentMethodModel.id == payment_method_id,
                        PaymentMethodModel.status == "active",
                    )
                )
            ).scalar()
            if pm is None:
                return False
            await session.execute(
                insert(BillingAccountModel)
                .values(organization_id=organization_id)
                .on_conflict_do_nothing(index_elements=["organization_id"])
            )
            await session.execute(
                update(BillingAccountModel)
                .where(BillingAccountModel.organization_id == organization_id)
                .values(default_payment_method_id=pm, updated_at=func.now())
            )
            await session.commit()
            return True

    async def detach_payment_method(
        self, organization_id: int, payment_method_id: int
    ) -> bool:
        """Mark detached and clear it as default. False if not this org's."""
        async with self.async_session() as session:
            res = await session.execute(
                update(PaymentMethodModel)
                .where(
                    PaymentMethodModel.organization_id == organization_id,
                    PaymentMethodModel.id == payment_method_id,
                )
                .values(status="detached")
            )
            if res.rowcount == 0:
                return False
            await session.execute(
                update(BillingAccountModel)
                .where(
                    BillingAccountModel.organization_id == organization_id,
                    BillingAccountModel.default_payment_method_id == payment_method_id,
                )
                .values(default_payment_method_id=None, updated_at=func.now())
            )
            await session.commit()
            return True

    # -------------------------------------------------------- trial grants
    async def get_trial_grant(self, organization_id: int) -> Optional[TrialGrantModel]:
        async with self.async_session() as session:
            return (
                await session.execute(
                    select(TrialGrantModel).where(
                        TrialGrantModel.organization_id == organization_id
                    )
                )
            ).scalars().first()

    async def create_trial_grant(
        self,
        organization_id: int,
        *,
        email_hash: str,
        days: int,
        minutes,
        user_id: Optional[int] = None,
        device_hash: Optional[str] = None,
        ip: Optional[str] = None,
    ) -> Optional[TrialGrantModel]:
        """None if the org or the email hash already has a trial (no error)."""
        async with self.async_session() as session:
            row_id = (
                await session.execute(
                    insert(TrialGrantModel)
                    .values(
                        organization_id=organization_id,
                        user_id=user_id,
                        email_hash=email_hash,
                        device_hash=device_hash,
                        ip=ip,
                        days=days,
                        minutes=minutes,
                    )
                    .on_conflict_do_nothing()
                    .returning(TrialGrantModel.id)
                )
            ).scalar()
            if row_id is not None:
                await add_outbox_event(
                    session,
                    event_type="trial.granted",
                    aggregate_type="organization",
                    aggregate_id=organization_id,
                    source="api/billing_trial",
                    organization_id=organization_id,
                    data={
                        "organization_id": organization_id,
                        "days": days,
                        "minutes": str(minutes),
                        "user_id": user_id,
                    },
                )
            await session.commit()
            if row_id is None:
                return None
            return await session.get(TrialGrantModel, row_id)

    async def find_trial_abuse_signals(
        self,
        *,
        email_hash: Optional[str] = None,
        device_hash: Optional[str] = None,
        ip: Optional[str] = None,
        ip_since: Optional[datetime] = None,
    ) -> dict[str, int]:
        """Counts of earlier trials by email hash, device hash, and by IP
        (since `ip_since`, e.g. the last 24 h). Policy lives in slice 7."""

        async def count(session, *conds) -> int:
            return (
                await session.execute(
                    select(func.count()).select_from(TrialGrantModel).where(*conds)
                )
            ).scalar() or 0

        async with self.async_session() as session:
            out = {"email": 0, "device": 0, "ip": 0}
            if email_hash:
                out["email"] = await count(session, TrialGrantModel.email_hash == email_hash)
            if device_hash:
                out["device"] = await count(session, TrialGrantModel.device_hash == device_hash)
            if ip:
                conds = [TrialGrantModel.ip == ip]
                if ip_since:
                    conds.append(TrialGrantModel.granted_at >= ip_since)
                out["ip"] = await count(session, *conds)
            return out

    # ------------------------------------------------ webhook event store
    async def insert_webhook_event_if_new(
        self,
        provider: str,
        event_id: str,
        *,
        livemode: bool,
        type: str,
        occurred_at: Optional[datetime] = None,
        payload: Optional[dict] = None,
    ) -> Optional[int]:
        """Row id of the new event, or None if (provider, event_id) was seen."""
        async with self.async_session() as session:
            row_id = (
                await session.execute(
                    insert(ProviderWebhookEventModel)
                    .values(
                        provider=provider,
                        event_id=event_id,
                        livemode=livemode,
                        type=type,
                        occurred_at=occurred_at,
                        payload=payload,
                    )
                    .on_conflict_do_nothing(index_elements=["provider", "event_id"])
                    .returning(ProviderWebhookEventModel.id)
                )
            ).scalar()
            await session.commit()
            return row_id

    async def get_webhook_event(
        self, event_row_id: int
    ) -> Optional[ProviderWebhookEventModel]:
        async with self.async_session() as session:
            return await session.get(ProviderWebhookEventModel, event_row_id)

    async def list_webhook_events(
        self,
        status: Optional[str] = None,
        *,
        older_than: Optional[datetime] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ProviderWebhookEventModel]:
        """Newest first; `older_than` (received_at) supports the retry sweep."""
        stmt = (
            select(ProviderWebhookEventModel)
            .order_by(ProviderWebhookEventModel.received_at.desc(), ProviderWebhookEventModel.id.desc())
            .limit(limit)
            .offset(offset)
        )
        if status:
            stmt = stmt.where(ProviderWebhookEventModel.status == status)
        if older_than:
            stmt = stmt.where(ProviderWebhookEventModel.received_at < older_than)
        async with self.async_session() as session:
            return list((await session.execute(stmt)).scalars())

    async def prune_webhook_payloads(
        self, older_than: datetime, limit: int = 1000
    ) -> int:
        """Null the payload of terminal events received before `older_than`.
        Rows stay (dedupe record). Returns rows pruned this call."""
        ids = (
            select(ProviderWebhookEventModel.id)
            .where(
                ProviderWebhookEventModel.status.in_(("processed", "ignored")),
                ProviderWebhookEventModel.received_at < older_than,
                ProviderWebhookEventModel.payload.isnot(None),
            )
            .order_by(ProviderWebhookEventModel.id)
            .limit(limit)
        )
        async with self.async_session() as session:
            res = await session.execute(
                update(ProviderWebhookEventModel)
                .where(ProviderWebhookEventModel.id.in_(ids))
                .values(payload=null())  # SQL NULL, not JSON null
            )
            await session.commit()
            return res.rowcount

    async def mark_webhook_event(
        self, event_row_id: int, status: str, error: Optional[str] = None
    ) -> bool:
        """Set status (processed/ignored/failed/pending); bumps attempts.
        Only moves rows that are still pending/failed: False if nothing changed
        (e.g. another worker already processed it)."""
        if status not in ("pending", "processed", "ignored", "failed"):
            raise ValueError(f"bad status {status!r}")
        done = status in ("processed", "ignored")
        async with self.async_session() as session:
            res = await session.execute(
                update(ProviderWebhookEventModel)
                .where(
                    ProviderWebhookEventModel.id == event_row_id,
                    ProviderWebhookEventModel.status.in_(("pending", "failed")),
                )
                .values(
                    status=status,
                    last_error=error,
                    attempts=ProviderWebhookEventModel.attempts + 1,
                    processed_at=datetime.now(timezone.utc) if done else None,
                )
            )
            await session.commit()
            return res.rowcount > 0
