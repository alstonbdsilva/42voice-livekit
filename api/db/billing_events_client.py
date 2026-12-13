"""Transactional application of normalized webhook events (billing-design.md
3.2 and 4, stage 5).

`apply_billing_webhook_event` runs ONE DB transaction: lock the event row
(FOR UPDATE SKIP LOCKED), stop if already processed, then for every normalized
event lock the org's billing_accounts row and apply its effect: payment and
subscription rows, money entries, minute grants (via the ledger client with
`session=`), refund reversals. Marks the event processed. All or nothing.

Exactly-once: the event row lock + status, plus ledger idempotency keys
(`pay:{payment_id}`, `grant:payment:{payment_id}`, `refund:{provider}:{refund_id}`).

Slice 3's payment/subscription writers open and commit their own sessions, so
the same writes are done here inside the caller's session instead.
Money ledger entries use unit = currency code and MAJOR units (minor / 100;
v1 accepts 2-decimal currencies only).

Relies on the ledger mixin (`_lock_account`, `_open_txn`, `grant_minutes`)
being composed into the same DBClient.
"""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Callable, Optional

from loguru import logger
from sqlalchemy import or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.base_client import BaseDBClient
from api.db.outbox import add_outbox_event
from api.db.models import (
    BillingAccountModel,
    LedgerEntryModel,
    LedgerGrantModel,
    LedgerTransactionModel,
    PaymentMethodModel,
    PaymentModel,
    PlanModel,
    PlanPriceModel,
    ProviderWebhookEventModel,
    SubscriptionModel,
)

_SOURCE_BY_KIND = {
    "pack": "pack",
    "auto_topup": "auto_topup",
    "subscription_initial": "subscription",
    "subscription_renewal": "subscription",
    "migration": "migration",
}
_LIVE_SUB_INDEX = "uq_subscriptions_one_live_per_org"
_SUB_STATUSES = ("incomplete", "active", "past_due", "canceled")
_FINAL_PAYMENT = ("succeeded", "refunded", "needs_review")
_DUP_SUB_CODE = "second_subscription"
# Stripe's default Checkout Session lifetime; the adapter sets no expires_at.
CHECKOUT_SESSION_LIFETIME = timedelta(hours=24)
_PM_DISPLAY = ("type", "brand", "last4", "exp_month", "exp_year", "fingerprint", "country")


ZERO = Decimal(0)
_OUTBOX_BILLING_TYPES = frozenset(
    {"payment.succeeded", "payment.failed", "subscription.renewed", "subscription.canceled"}
)


def _major(minor: int) -> Decimal:
    return Decimal(minor) / Decimal(100)


class _Resolved:
    def __init__(self, org: int, payment, sub, pm):
        self.org, self.payment, self.sub, self.pm = org, payment, sub, pm


class BillingEventsClient(BaseDBClient):
    """Provider webhook event application (slice 8)."""

    async def apply_billing_webhook_event(
        self,
        event_row_id: int,
        events: list,
        *,
        provider_livemode: bool,
        card_currency: Optional[Callable[[str], str]] = None,
    ) -> str:
        """Apply `events` (NormalizedEvent list) for one stored webhook row.

        Returns "processed" | "ignored" | "busy" (another worker holds the row).
        Raises on any failure; nothing is committed then.
        `card_currency(country) -> currency` enables arbitrage rule 2 (6.4).
        """
        async with self.async_session() as s:
            row = (
                await s.execute(
                    select(ProviderWebhookEventModel)
                    .where(ProviderWebhookEventModel.id == event_row_id)
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if row is None:
                return "busy"
            if row.status in ("processed", "ignored"):
                return row.status
            if row.livemode != provider_livemode or any(
                e.livemode != provider_livemode for e in events
            ):
                status = "ignored"  # a test event can never credit a live account
            else:
                for ev in events:
                    # ordering compares timestamps: never let a bad one burn retries
                    if ev.occurred_at is None:
                        ev.occurred_at = row.occurred_at or row.received_at
                    elif ev.occurred_at.tzinfo is None:
                        ev.occurred_at = ev.occurred_at.replace(tzinfo=UTC)
                    handler = getattr(self, "_on_" + ev.type.replace(".", "_"), None)
                    if handler is None:
                        logger.info(f"billing webhook {event_row_id}: no handler for {ev.type}")
                        continue
                    await handler(s, ev, card_currency)
                    await self._emit_billing_event(s, ev)
                status = "processed"
            row.status = status
            row.last_error = None
            row.processed_at = datetime.now(UTC)
            duplicates, provider_code = s.info.pop("dup_subs", []), row.provider
            await s.commit()
        for payment_id, sub_id in duplicates:
            await self._cancel_duplicate_subscription(provider_code, payment_id, sub_id)
        return status

    async def _emit_billing_event(self, s: AsyncSession, ev) -> None:
        """Outbox row for the event types in the catalog, in the applying transaction.

        Only mirrors what the handler just applied; never alters billing state.
        """
        if ev.type not in _OUTBOX_BILLING_TYPES:
            return
        payload = {"provider": ev.provider}
        if ev.type == "payment.succeeded":
            payload |= {
                "order_id": ev.order_id,
                "provider_payment_id": ev.provider_payment_id,
                "provider_invoice_id": ev.provider_invoice_id,
                "amount_minor": ev.amount_minor,
                "currency": ev.currency,
            }
        elif ev.type == "payment.failed":
            payload |= {
                "order_id": ev.order_id,
                "provider_payment_id": ev.provider_payment_id,
                "failure_code": ev.failure_code,
            }
        else:
            payload |= {"provider_subscription_id": ev.provider_subscription_id}
            if ev.type == "subscription.renewed":
                payload |= {
                    "provider_invoice_id": ev.provider_invoice_id,
                    "period_start": ev.period_start.isoformat() if ev.period_start else None,
                    "period_end": ev.period_end.isoformat() if ev.period_end else None,
                }
        resolved = await self._resolve(s, ev, required=False)  # same txn, lock already held
        if ev.type == "payment.succeeded" and not (
            resolved and resolved.payment is not None and resolved.payment.status == "succeeded"
        ):
            return  # needs_review (amount/currency mismatch) or refunded: nothing was granted
        await add_outbox_event(
            s,
            event_type=ev.type,
            aggregate_type="provider_event",
            aggregate_id=ev.provider_event_id,
            source="api/billing_events",
            organization_id=resolved.org if resolved else None,
            data=payload,
        )

    async def _cancel_duplicate_subscription(self, provider_code: str, payment_id, sub_id: str) -> None:
        """After commit: stop the gateway billing a subscription we cannot honour."""
        from api.services.billing.providers.base import get_provider  # lazy: avoid import cycle

        try:
            provider = get_provider(provider_code)
            if provider is None:
                raise RuntimeError(f"provider {provider_code!r} not configured")
            await provider.cancel_subscription_now(sub_id)
            return
        except Exception as e:  # noqa: BLE001
            logger.error(f"could not cancel duplicate subscription {sub_id} (payment {payment_id}): {e}")
        async with self.async_session() as s:
            p = await s.get(PaymentModel, payment_id)
            if p is not None:
                p.failure_code = f"{_DUP_SUB_CODE}_cancel_failed:{sub_id}"
                await s.commit()

    async def has_open_subscription_checkout(self, org_id: int) -> bool:
        """A subscription checkout still payable: its webhook has not made a subscription row yet."""
        async with self.async_session() as s:
            return (
                await s.execute(
                    select(PaymentModel.id)
                    .where(
                        PaymentModel.organization_id == org_id,
                        PaymentModel.kind == "subscription_initial",
                        PaymentModel.status.in_(("pending", "requires_action")),
                        PaymentModel.created_at > datetime.now(UTC) - CHECKOUT_SESSION_LIFETIME,
                    )
                    .limit(1)
                )
            ).first() is not None

    async def settle_needs_review_payment(self, payment_id: str) -> Optional[str]:
        """Admin clear-review to succeeded: status change, money entries and
        minute grant (same idempotency keys as the webhook) in ONE transaction.
        Returns None if the payment is missing or not needs_review."""
        async with self.async_session() as s:
            p = await s.get(PaymentModel, uuid.UUID(str(payment_id)))
            if p is None:
                return None
            await self._lock_account(s, p.organization_id)
            await s.refresh(p)
            if p.status != "needs_review":
                return None
            p.status, p.failure_code = "succeeded", None
            p.paid_at = p.paid_at or datetime.now(UTC)
            sub = await s.get(SubscriptionModel, p.subscription_id) if p.subscription_id else None
            await self._grant_success(
                s, p, expires_at=sub.current_period_end if sub else None,
                subscription_id=sub.id if sub else None,
            )
            await s.commit()
            return "succeeded"

    # ------------------------------------------------------------ resolution
    async def _find(self, s: AsyncSession, ev, *, lock: bool):
        """(payment, sub, pm) matching the event. With lock=True the rows are
        re-read fresh and locked FOR UPDATE (only after the org lock is held,
        so a row created by a concurrent worker is seen, not missed)."""

        def q(stmt):
            if lock:
                stmt = stmt.with_for_update().execution_options(populate_existing=True)
            return s.execute(stmt)

        payment = sub = pm = None
        if ev.order_id:
            payment = (
                await q(select(PaymentModel).where(PaymentModel.id == uuid.UUID(str(ev.order_id))))
            ).scalars().first()
            if payment is not None and payment.provider != ev.provider:
                raise ValueError("order belongs to another provider")
        if payment is None:
            conds = [
                col == val
                for col, val in (
                    (PaymentModel.provider_payment_id, ev.provider_payment_id),
                    (PaymentModel.provider_invoice_id, ev.provider_invoice_id),
                )
                if val
            ]
            if conds:
                payment = (
                    await q(select(PaymentModel).where(PaymentModel.provider == ev.provider, or_(*conds)))
                ).scalars().first()
        if ev.provider_subscription_id:
            sub = (
                await q(
                    select(SubscriptionModel).where(
                        SubscriptionModel.provider_subscription_id == ev.provider_subscription_id
                    )
                )
            ).scalars().first()
        pm_id = (ev.payment_method or {}).get("provider_pm_id")
        if pm_id:
            pm = (
                await q(
                    select(PaymentMethodModel).where(
                        PaymentMethodModel.provider == ev.provider,
                        PaymentMethodModel.provider_pm_id == pm_id,
                    )
                )
            ).scalars().first()
        return payment, sub, pm

    async def _resolve(self, s: AsyncSession, ev, *, required: bool = True) -> Optional[_Resolved]:
        """Org from OUR rows (order id, subscription, payment refs, payment
        method, customer id); lock that org; then re-read every row under the
        lock. Mismatches raise."""
        orgs = {x.organization_id for x in await self._find(s, ev, lock=False) if x is not None}
        customer_orgs = set()
        if ev.provider_customer_id:
            customer_orgs = set(
                (
                    await s.execute(
                        select(BillingAccountModel.organization_id).where(
                            BillingAccountModel.provider_customer_id == ev.provider_customer_id
                        )
                    )
                ).scalars()
            )
        if not orgs:
            orgs = customer_orgs
        if len(orgs) > 1:
            raise ValueError(f"event {ev.provider_event_id} points at several orgs")
        if not orgs:
            if required:
                raise LookupError(f"event {ev.provider_event_id}: no matching order/subscription")
            return None
        org = orgs.pop()
        if customer_orgs - {org}:
            raise ValueError("customer id belongs to another org")
        await self._lock_account(s, org)
        payment, sub, pm = await self._find(s, ev, lock=True)
        if {x.organization_id for x in (payment, sub, pm) if x is not None} - {org}:
            raise ValueError(f"event {ev.provider_event_id} points at several orgs")
        return _Resolved(org, payment, sub, pm)

    async def _account(self, s: AsyncSession, org: int) -> BillingAccountModel:
        return await s.get(BillingAccountModel, org, populate_existing=True)

    # ----------------------------------------------------------- money/grant
    async def _post_money(self, s: AsyncSession, p: PaymentModel) -> None:
        txn_id, existing = await self._open_txn(
            s, p.organization_id, f"pay:{p.id}", kind="payment", ref_type="payment", ref_id=str(p.id)
        )
        if existing is not None:
            return
        gross, tax = p.amount_minor + p.tax_minor, p.tax_minor
        self._money(s, txn_id, p, [("clearing", gross), ("revenue", -(gross - tax)), ("tax", -tax)])

    def _money(self, s, txn_id, p: PaymentModel, rows) -> None:
        s.add_all(
            LedgerEntryModel(
                txn_id=txn_id,
                organization_id=p.organization_id,
                account=account,
                unit=p.currency.upper(),
                amount=_major(minor),
            )
            for account, minor in rows
            if minor
        )

    async def _settle_payment(
        self,
        s: AsyncSession,
        p: PaymentModel,
        ev,
        card_currency,
        *,
        expires_at: Optional[datetime] = None,
        subscription_id: Optional[int] = None,
    ) -> None:
        """Success: amount check, payment row, money entries, grant, binding."""
        if p.status in ("needs_review", "refunded"):
            return
        if p.status == "succeeded":  # a second success event: links only, no re-check
            p.provider_payment_id = p.provider_payment_id or ev.provider_payment_id
            p.provider_invoice_id = p.provider_invoice_id or ev.provider_invoice_id
            p.invoice_url = p.invoice_url or ev.invoice_url
            return
        p.provider_payment_id = p.provider_payment_id or ev.provider_payment_id
        p.provider_invoice_id = p.provider_invoice_id or ev.provider_invoice_id
        p.invoice_url = ev.invoice_url or p.invoice_url
        pm = ev.payment_method or {}
        if pm.get("last4"):
            p.payment_method_summary = f"{pm.get('brand') or pm.get('type') or 'card'} ending {pm['last4']}"
        elif pm.get("type"):  # UPI, netbanking, PayPal, Revolut Pay: no card digits to show
            p.payment_method_summary = str(pm["type"])
        tax = ev.tax_minor or 0
        if ev.amount_minor != p.amount_minor + tax or (ev.currency or "").upper() != p.currency.upper():
            logger.warning(f"payment {p.id}: amount/currency mismatch, needs review")
            p.status, p.failure_code = "needs_review", "amount_mismatch"
            return
        p.status, p.tax_minor = "succeeded", tax
        if p.provider == "razorpay" and not p.invoice_number:
            # Stripe issues its own legal invoices; ours (Indian entity) are numbered here.
            p.invoice_number = await self._next_invoice_number(s, "IN")
        p.paid_at = p.paid_at or ev.occurred_at or datetime.now(UTC)
        await self._grant_success(
            s, p, expires_at=expires_at, subscription_id=subscription_id, pm=pm, card_currency=card_currency
        )

    async def _next_invoice_number(self, s: AsyncSession, entity: str) -> str:
        """Gapless per-entity counter in `plan_settings`; the row lock serialises
        callers and a rolled-back payment rolls the number back with it.
        Format/financial-year prefix is a tax-owner decision (billing-design 9.4)."""
        key = f"billing.invoice_seq.{entity.lower()}"
        await s.execute(
            text(
                "INSERT INTO plan_settings (key, value, updated_at) "
                "VALUES (:k, '{\"n\": 0}'::json, now()) ON CONFLICT (key) DO NOTHING"
            ),
            {"k": key},
        )
        n = (
            await s.execute(
                text(
                    "UPDATE plan_settings SET value = json_build_object('n', (value->>'n')::int + 1), "
                    "updated_at = now() WHERE key = :k RETURNING (value->>'n')::int"
                ),
                {"k": key},
            )
        ).scalar_one()
        return f"INV-{entity.upper()}-{n:06d}"

    async def _grant_success(
        self, s, p: PaymentModel, *, expires_at=None, subscription_id=None, pm=None, card_currency=None
    ) -> None:
        """Money entries + minute grant + account binding for a succeeded payment."""
        await s.flush()
        await self._post_money(s, p)
        plan = await s.get(PlanModel, p.plan_id) if p.plan_id else None
        if plan is None:
            if p.kind != "setup":
                raise LookupError(f"payment {p.id}: plan missing, cannot grant")
        else:
            await self.grant_minutes(
                p.organization_id,
                plan.minutes,
                _SOURCE_BY_KIND.get(p.kind, "pack"),
                f"grant:payment:{p.id}",
                expires_at or datetime.now(UTC) + timedelta(days=plan.validity_days),
                payment_id=p.id,
                subscription_id=subscription_id,
                session=s,
            )
        await self._bind_account(s, p, pm or {}, card_currency)

    async def _bind_account(self, s, p: PaymentModel, pm: dict, card_currency) -> None:
        """6.4: first successful payment locks the binding; arbitrage rule 2."""
        acct = await self._account(s, p.organization_id)
        if acct.bound_at is not None:
            return
        acct.bound_at = datetime.now(UTC)
        country, cur = pm.get("country"), (acct.currency or "").upper()
        if (
            card_currency
            and p.provider == "stripe"
            and country
            and cur
            and cur != "USD"
            and card_currency(country) != cur
        ):
            acct.region_flag = True

    # -------------------------------------------------------------- payments
    async def _on_payment_succeeded(self, s, ev, card_currency) -> None:
        r = await self._resolve(s, ev)
        if r.payment is None:
            raise LookupError(f"event {ev.provider_event_id}: payment not found")
        await self._settle_payment(s, r.payment, ev, card_currency)

    async def _on_payment_failed(self, s, ev, card_currency) -> None:
        r = await self._resolve(s, ev)
        p = r.payment
        if p is None or p.status in _FINAL_PAYMENT or p.status == "failed":
            return
        p.status, p.failure_code = "failed", ev.failure_code
        if p.kind == "auto_topup":
            acct = await self._account(s, r.org)
            acct.auto_topup_failures += 1
            if acct.auto_topup_failures >= 2:
                acct.auto_topup_enabled = False

    async def _on_payment_action_required(self, s, ev, card_currency) -> None:
        r = await self._resolve(s, ev)
        p = r.payment
        if p is None or p.status not in ("pending", "requires_action"):
            return
        p.status = "requires_action"
        # no action_url column: the hosted invoice page is where the user authenticates
        p.invoice_url = ev.action_url or ev.invoice_url or p.invoice_url

    async def _on_refund_succeeded(self, s, ev, card_currency) -> None:
        if not ev.provider_refund_id or not ev.amount_minor or ev.amount_minor <= 0:
            raise ValueError("refund event needs provider_refund_id and a positive amount")
        r = await self._resolve(s, ev)
        p = r.payment
        if p is None:
            raise LookupError(f"refund {ev.provider_refund_id}: payment not found")
        if ev.currency and ev.currency.upper() != p.currency.upper():
            logger.warning(f"payment {p.id}: refund currency mismatch, needs review")
            p.status, p.failure_code = "needs_review", "refund_currency_mismatch"
            return
        txn_id, existing = await self._open_txn(
            s, r.org, f"refund:{ev.provider}:{ev.provider_refund_id}", kind="refund",
            ref_type="payment", ref_id=str(p.id),
        )
        if existing is not None:
            return
        x, gross = ev.amount_minor, p.amount_minor + p.tax_minor
        money_posted = (
            await s.execute(
                select(LedgerTransactionModel.id).where(
                    LedgerTransactionModel.idempotency_key == f"pay:{p.id}"
                )
            )
        ).scalar_one_or_none()
        if money_posted:
            tax_part = p.tax_minor * x // gross if gross else 0
            self._money(s, txn_id, p, [("clearing", -x), ("revenue", x - tax_part), ("tax", tax_part)])
        p.refunded_minor += x
        full = p.refunded_minor >= gross
        if full:
            p.status = "refunded"
        lots = (
            await s.execute(
                select(LedgerGrantModel)
                .where(
                    LedgerGrantModel.organization_id == r.org,
                    LedgerGrantModel.payment_id == p.id,
                    LedgerGrantModel.revoked_at.is_(None),
                )
                .with_for_update()
            )
        ).scalars().all()
        now = datetime.now(UTC)
        for lot in lots:
            # partial refund revokes the refunded share of the lot; full revokes what is left
            share = (lot.amount * x / gross).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP) if gross else ZERO
            take = lot.remaining if full else min(lot.remaining, share)
            if take > 0:
                s.add_all(
                    [
                        LedgerEntryModel(txn_id=txn_id, organization_id=r.org, account="wallet",
                                         unit=lot.unit, amount=-take, grant_id=lot.id),
                        LedgerEntryModel(txn_id=txn_id, organization_id=r.org, account="issued",
                                         unit=lot.unit, amount=take),
                    ]
                )
                lot.remaining = lot.remaining - take
            if full:
                lot.revoked_at = now

    async def _on_dispute_opened(self, s, ev, card_currency) -> None:
        r = await self._resolve(s, ev)
        if r.payment is not None:
            r.payment.status = "needs_review"
        (await self._account(s, r.org)).auto_topup_enabled = False
        logger.warning(f"billing dispute opened: org {r.org}, payment {getattr(r.payment, 'id', None)}")

    # --------------------------------------------------------- subscriptions
    @staticmethod
    def _stale(sub, ev) -> bool:
        return bool(sub and sub.last_event_at and ev.occurred_at < sub.last_event_at)

    async def _write_subscription(self, s, r: _Resolved, ev, **fields: Any):
        """Insert/update the subscription. None if the org already has another
        live subscription (partial unique index): the order goes needs_review."""
        order = r.payment if r.payment is not None and r.payment.kind == "subscription_initial" else None
        await s.flush()  # keep earlier changes out of the savepoint below
        sub = r.sub
        if sub is None and (order is None or order.plan_id is None or order.plan_price_id is None):
            raise LookupError(f"subscription {ev.provider_subscription_id} unknown and no order")
        if sub is not None and sub.status == "canceled":
            fields.pop("status", None)  # canceled is final
        try:
            # begin_nested() autoflushes, so every change goes inside the savepoint
            async with s.begin_nested():
                if sub is None:
                    sub = SubscriptionModel(
                        organization_id=r.org,
                        provider_subscription_id=ev.provider_subscription_id,
                        plan_id=order.plan_id,
                        plan_price_id=order.plan_price_id,
                        provider=ev.provider,
                        livemode=ev.livemode,
                        status="incomplete",
                    )
                    s.add(sub)
                for k, v in fields.items():
                    setattr(sub, k, v)
                sub.last_event_at = ev.occurred_at
                await s.flush()
        except IntegrityError as e:
            if _LIVE_SUB_INDEX not in str(e.orig):
                raise  # any other conflict: let the job retry
            logger.warning(f"org {r.org}: second live subscription {ev.provider_subscription_id}")
            if order is not None and order.status not in ("succeeded", "refunded"):
                order.status = "needs_review"
                order.failure_code = f"{_DUP_SUB_CODE}:{ev.provider_subscription_id}"
                s.info.setdefault("dup_subs", []).append((order.id, ev.provider_subscription_id))
            return None
        r.sub = sub
        if order is not None and order.subscription_id is None:
            order.subscription_id = sub.id
        return sub

    async def _on_subscription_updated(self, s, ev, card_currency) -> None:
        r = await self._resolve(s, ev)
        if self._stale(r.sub, ev):
            return
        fields: dict[str, Any] = {}
        if ev.status in _SUB_STATUSES:  # unknown statuses are ignored, not retried
            fields["status"] = ev.status
            if ev.status == "canceled":
                fields["canceled_at"] = ev.occurred_at
        if ev.cancel_at_period_end is not None:
            fields["cancel_at_period_end"] = ev.cancel_at_period_end
        if ev.period_start:
            fields["current_period_start"] = ev.period_start
        if ev.period_end:
            fields["current_period_end"] = ev.period_end
        await self._write_subscription(s, r, ev, **fields)

    async def _on_subscription_past_due(self, s, ev, card_currency) -> None:
        r = await self._resolve(s, ev)
        if not self._stale(r.sub, ev):
            await self._write_subscription(s, r, ev, status="past_due")

    async def _on_subscription_canceled(self, s, ev, card_currency) -> None:
        r = await self._resolve(s, ev)
        if not self._stale(r.sub, ev):
            await self._write_subscription(s, r, ev, status="canceled", canceled_at=ev.occurred_at)

    async def _on_subscription_renewed(self, s, ev, card_currency) -> None:
        if not ev.provider_invoice_id or not ev.provider_subscription_id:
            raise ValueError("subscription.renewed needs invoice and subscription ids")
        r = await self._resolve(s, ev)
        if r.sub is None and await self._renewal_for_duplicate(s, r, ev):
            return
        order = r.payment if r.payment is not None and r.payment.kind == "subscription_initial" else None
        # State only moves forward; the grant below is keyed by invoice, so a
        # stale renewal still pays out exactly once.
        conflict = False
        if not self._stale(r.sub, ev):
            fields = {"status": "active"}
            if ev.period_start:
                fields["current_period_start"] = ev.period_start
            if ev.period_end:
                fields["current_period_end"] = ev.period_end
            conflict = await self._write_subscription(s, r, ev, **fields) is None
        sub = r.sub  # None only if a brand-new subscription hit the live-sub conflict
        pay = (
            await s.execute(
                select(PaymentModel)
                .where(
                    PaymentModel.provider == ev.provider,
                    PaymentModel.provider_invoice_id == ev.provider_invoice_id,
                )
                .with_for_update()
            )
        ).scalars().first()
        if pay is None and order is not None and order.provider_invoice_id is None:
            pay = order
        if pay is None and sub is not None:  # first invoice whose event carried no order id
            pay = (
                await s.execute(
                    select(PaymentModel)
                    .where(
                        PaymentModel.organization_id == r.org,
                        PaymentModel.subscription_id == sub.id,
                        PaymentModel.kind == "subscription_initial",
                        PaymentModel.provider_invoice_id.is_(None),
                        PaymentModel.status.in_(("pending", "requires_action")),
                    )
                    .with_for_update()
                )
            ).scalars().first()
        if pay is None:
            src = sub or order
            price = await s.get(PlanPriceModel, src.plan_price_id)
            pay = PaymentModel(
                organization_id=r.org,
                provider=ev.provider,
                livemode=ev.livemode,
                kind="subscription_renewal",
                plan_id=src.plan_id,
                plan_price_id=src.plan_price_id,
                subscription_id=sub.id if sub else None,
                amount_minor=price.amount_minor,
                tax_minor=0,
                currency=price.currency,
                provider_invoice_id=ev.provider_invoice_id,
                status="pending",
                refunded_minor=0,
            )
            s.add(pay)
            await s.flush()
        if pay.organization_id != r.org:
            raise ValueError("invoice belongs to another org")
        if conflict:  # money arrived for a subscription we cannot activate: keep a record
            pay.provider_invoice_id = pay.provider_invoice_id or ev.provider_invoice_id
            pay.provider_payment_id = pay.provider_payment_id or ev.provider_payment_id
            if pay.status not in ("succeeded", "refunded"):
                already = pay.failure_code and pay.failure_code.startswith(_DUP_SUB_CODE)
                pay.status = "needs_review"
                pay.failure_code = f"{_DUP_SUB_CODE}:{ev.provider_subscription_id}"
                if not already:  # _write_subscription already queued the cancel for the order
                    s.info.setdefault("dup_subs", []).append((pay.id, ev.provider_subscription_id))
            return
        pay.subscription_id = pay.subscription_id or sub.id
        await self._settle_payment(
            s, pay, ev, card_currency,
            expires_at=ev.period_end or sub.current_period_end,
            subscription_id=sub.id,
        )

    async def _renewal_for_duplicate(self, s, r: _Resolved, ev) -> bool:
        """A renewal for a provider subscription we refused as a duplicate: keep
        the invoice as needs_review instead of failing forever. True if handled."""
        sid = ev.provider_subscription_id
        dup = (
            await s.execute(
                select(PaymentModel).where(
                    PaymentModel.organization_id == r.org,
                    PaymentModel.provider == ev.provider,
                    PaymentModel.failure_code.in_(
                        (f"{_DUP_SUB_CODE}:{sid}", f"{_DUP_SUB_CODE}_cancel_failed:{sid}")
                    ),
                )
            )
        ).scalars().first()
        if dup is None:
            return False
        pay = (
            await s.execute(
                select(PaymentModel).where(
                    PaymentModel.provider == ev.provider,
                    PaymentModel.provider_invoice_id == ev.provider_invoice_id,
                )
            )
        ).scalars().first()
        if pay is not None:
            return True  # already recorded
        if dup.provider_invoice_id is None:
            dup.provider_invoice_id, dup.provider_payment_id = ev.provider_invoice_id, ev.provider_payment_id
            return True
        s.add(
            PaymentModel(
                organization_id=r.org, provider=ev.provider, livemode=ev.livemode,
                kind="subscription_renewal", plan_id=dup.plan_id, plan_price_id=dup.plan_price_id,
                amount_minor=ev.amount_minor or dup.amount_minor, tax_minor=0, currency=dup.currency,
                provider_invoice_id=ev.provider_invoice_id, provider_payment_id=ev.provider_payment_id,
                status="needs_review", failure_code=dup.failure_code, refunded_minor=0,
            )
        )
        return True

    # ------------------------------------------------------- payment methods
    async def _on_payment_method_saved(self, s, ev, card_currency) -> None:
        data = ev.payment_method or {}
        if not data.get("provider_pm_id"):
            raise ValueError("payment_method.saved without provider_pm_id")
        r = await self._resolve(s, ev)
        pm = r.pm
        if pm is None:
            pm = PaymentMethodModel(
                organization_id=r.org,
                provider=ev.provider,
                provider_pm_id=data["provider_pm_id"],
                livemode=ev.livemode,
                type=data.get("type") or "card",
            )
            s.add(pm)
        for k in _PM_DISPLAY:
            if data.get(k) is not None:
                setattr(pm, k, data[k])
        pm.status = "active"
        if r.payment is not None and r.payment.kind == "setup" and r.payment.status in ("pending", "requires_action"):
            # a setup checkout carries no money: finishing it is only the status
            r.payment.status, r.payment.paid_at = "succeeded", ev.occurred_at
        await s.flush()
        acct = await self._account(s, r.org)
        if acct.default_payment_method_id is None or data.get("default"):
            acct.default_payment_method_id = pm.id

    async def _on_payment_method_removed(self, s, ev, card_currency) -> None:
        r = await self._resolve(s, ev, required=False)
        if r is None or r.pm is None:
            return
        r.pm.status = "detached"
        acct = await self._account(s, r.org)
        if acct.default_payment_method_id == r.pm.id:
            acct.default_payment_method_id = None
