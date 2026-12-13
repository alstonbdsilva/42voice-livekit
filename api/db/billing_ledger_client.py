"""Ledger core (billing-design.md 2.2-2.4).

Rules this file keeps:
- Every balance change runs in one DB transaction that first locks the org's
  `billing_accounts` row (`FOR UPDATE`). That lock serializes all balance
  changes for one org and is what stops concurrent overdraw.
- `ledger_transactions` / `ledger_entries` are insert-only. Each transaction's
  entries sum to zero per unit (checked by a deferred DB trigger at commit).
- The transaction row is inserted first with ON CONFLICT DO NOTHING on
  `idempotency_key`; a conflict means "already applied": the existing result
  is returned and nothing else is touched.
- `ledger_grants.remaining` and `usage_reservations` are the mutable caches,
  changed only inside the same locked transaction as the entries.

Every write method takes an optional `session`: pass one to run inside the
caller's transaction (the caller commits); omit it to run in a new one.
"""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, AsyncIterator, Optional

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.base_client import BaseDBClient
from api.db.outbox import add_outbox_event
from api.db.models import (
    BillingAccountModel,
    LedgerEntryModel,
    LedgerGrantModel,
    LedgerTransactionModel,
    SubscriptionModel,
    UsageReservationModel,
)

MIN = "min"
ZERO = Decimal("0")
DEFAULT_HOLD_MINUTES = Decimal("5")
MAX_HOLD_MINUTES = Decimal("20")
HOLD_GRACE = timedelta(minutes=10)
# Lots that count as "has paid" (Q5: an org that has ever paid keeps editing rights).
PAID_SOURCES = ("pack", "subscription", "auto_topup", "migration")


def _minutes(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def _live_lot(now: datetime):
    """Lot that counts toward the balance right now (2.3)."""
    return (
        LedgerGrantModel.remaining > 0,
        LedgerGrantModel.revoked_at.is_(None),
        or_(LedgerGrantModel.expires_at.is_(None), LedgerGrantModel.expires_at > now),
    )


class BillingLedgerClient(BaseDBClient):
    """Ledger core: account lock, grant, reserve, settle, release, expiries, state."""

    # ------------------------------------------------------------ plumbing
    @asynccontextmanager
    async def _ledger_session(
        self, session: Optional[AsyncSession]
    ) -> AsyncIterator[AsyncSession]:
        if session is not None:
            yield session
            return
        async with self.async_session() as own:
            yield own
            await own.commit()

    async def _lock_account(self, session: AsyncSession, organization_id: int) -> None:
        await session.execute(
            insert(BillingAccountModel)
            .values(organization_id=organization_id)
            .on_conflict_do_nothing(index_elements=["organization_id"])
        )
        await session.execute(
            select(BillingAccountModel.organization_id)
            .where(BillingAccountModel.organization_id == organization_id)
            .with_for_update()
        )

    async def _open_txn(
        self, session: AsyncSession, organization_id: int, idempotency_key: str, **fields
    ) -> tuple[Optional[int], Optional[LedgerTransactionModel]]:
        """Insert the transaction row. Returns (new_id, None) or (None, existing)."""
        txn_id = (
            await session.execute(
                insert(LedgerTransactionModel)
                .values(
                    organization_id=organization_id,
                    idempotency_key=idempotency_key,
                    **fields,
                )
                .on_conflict_do_nothing(index_elements=["idempotency_key"])
                .returning(LedgerTransactionModel.id)
            )
        ).scalar_one_or_none()
        if txn_id is not None:
            return txn_id, None
        existing = (
            await session.execute(
                select(LedgerTransactionModel).where(
                    LedgerTransactionModel.idempotency_key == idempotency_key
                )
            )
        ).scalar_one()
        if existing.organization_id != organization_id:
            raise ValueError(f"idempotency key {idempotency_key!r} belongs to another org")
        return None, existing

    def _entry(self, txn_id, organization_id, account, amount, grant_id=None):
        return LedgerEntryModel(
            txn_id=txn_id,
            organization_id=organization_id,
            account=account,
            unit=MIN,
            amount=amount,
            grant_id=grant_id,
        )

    async def _balance(self, session: AsyncSession, organization_id: int, now: datetime):
        """(lot minutes, held minutes) for the org at `now`."""
        lots = (
            await session.execute(
                select(func.coalesce(func.sum(LedgerGrantModel.remaining), 0)).where(
                    LedgerGrantModel.organization_id == organization_id, *_live_lot(now)
                )
            )
        ).scalar_one()
        held = (
            await session.execute(
                select(func.coalesce(func.sum(UsageReservationModel.minutes), 0)).where(
                    UsageReservationModel.organization_id == organization_id,
                    UsageReservationModel.status == "held",
                    UsageReservationModel.expires_at > now,
                )
            )
        ).scalar_one()
        return Decimal(lots), Decimal(held)

    async def _sources(self, session: AsyncSession, organization_id: int) -> set[str]:
        rows = await session.execute(
            select(LedgerGrantModel.source)
            .where(LedgerGrantModel.organization_id == organization_id)
            .distinct()
        )
        return set(rows.scalars().all())

    # ------------------------------------------------------------ public API
    async def ensure_billing_account(
        self, organization_id: int, session: Optional[AsyncSession] = None
    ) -> None:
        """Create the org's billing_accounts row if missing (idempotent)."""
        async with self._ledger_session(session) as s:
            await s.execute(
                insert(BillingAccountModel)
                .values(organization_id=organization_id)
                .on_conflict_do_nothing(index_elements=["organization_id"])
            )

    async def grant_minutes(
        self,
        organization_id: int,
        minutes: Any,
        source: str,
        idempotency_key: str,
        expires_at: Optional[datetime],
        *,
        payment_id=None,
        subscription_id: Optional[int] = None,
        actor_user_id: Optional[int] = None,
        memo: Optional[str] = None,
        meta: Optional[dict] = None,
        session: Optional[AsyncSession] = None,
    ) -> dict[str, Any]:
        """Create a lot: `wallet +N` (with grant_id), `issued -N`.

        Returns {applied, txn_id, grant_id}. A replayed key returns the
        original txn/grant with applied=False.
        """
        amount = _minutes(minutes)
        if amount <= 0:
            raise ValueError("grant minutes must be positive")
        async with self._ledger_session(session) as s:
            await self._lock_account(s, organization_id)
            txn_id, existing = await self._open_txn(
                s,
                organization_id,
                idempotency_key,
                kind="grant",
                ref_type="payment" if payment_id else source,
                ref_id=str(payment_id) if payment_id else None,
                actor_user_id=actor_user_id,
                memo=memo,
                meta=meta,
            )
            if existing is not None:
                grant_id = (
                    await s.execute(
                        select(LedgerEntryModel.grant_id).where(
                            LedgerEntryModel.txn_id == existing.id,
                            LedgerEntryModel.grant_id.is_not(None),
                        )
                    )
                ).scalar_one_or_none()
                return {"applied": False, "txn_id": existing.id, "grant_id": grant_id}
            lot = LedgerGrantModel(
                organization_id=organization_id,
                unit=MIN,
                amount=amount,
                remaining=amount,
                source=source,
                payment_id=payment_id,
                subscription_id=subscription_id,
                expires_at=expires_at,
            )
            s.add(lot)
            await s.flush()
            s.add_all(
                [
                    self._entry(txn_id, organization_id, "wallet", amount, lot.id),
                    self._entry(txn_id, organization_id, "issued", -amount),
                ]
            )
            await s.flush()
            return {"applied": True, "txn_id": txn_id, "grant_id": lot.id}

    async def clawback_minutes(
        self,
        organization_id: int,
        minutes: Any,
        idempotency_key: str,
        *,
        actor_user_id: Optional[int] = None,
        memo: Optional[str] = None,
        session: Optional[AsyncSession] = None,
    ) -> dict[str, Any]:
        """Admin debit: take minutes from live lots, earliest expiry first.

        Per lot `wallet -s` (grant_id), `issued +s` (reverses the issuance).
        Refuses (applied=False, insufficient=True) if more than the available
        (live minus held) balance. Returns {applied, txn_id, insufficient, available}.
        """
        amount = _minutes(minutes)
        if amount <= 0:
            raise ValueError("clawback minutes must be positive")
        now = datetime.now(UTC)
        async with self._ledger_session(session) as s:
            await self._lock_account(s, organization_id)
            existing = (
                await s.execute(
                    select(LedgerTransactionModel).where(
                        LedgerTransactionModel.idempotency_key == idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                if existing.organization_id != organization_id:
                    raise ValueError(f"idempotency key {idempotency_key!r} belongs to another org")
                return {"applied": False, "txn_id": existing.id, "insufficient": False, "available": None}
            lots_total, held = await self._balance(s, organization_id, now)
            available = max(lots_total - held, ZERO)
            if amount > available:
                return {"applied": False, "txn_id": None, "insufficient": True, "available": available}
            lots = (
                (
                    await s.execute(
                        select(LedgerGrantModel)
                        .where(LedgerGrantModel.organization_id == organization_id, *_live_lot(now))
                        .order_by(LedgerGrantModel.expires_at.asc().nulls_last(), LedgerGrantModel.id)
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            txn_id, _ = await self._open_txn(
                s, organization_id, idempotency_key, kind="adjustment", ref_type="admin",
                actor_user_id=actor_user_id, memo=memo, meta={"minutes": str(-amount)},
            )
            left = amount
            for lot in lots:
                if left <= 0:
                    break
                step = min(lot.remaining, left)
                lot.remaining -= step
                left -= step
                s.add_all(
                    [
                        self._entry(txn_id, organization_id, "wallet", -step, lot.id),
                        self._entry(txn_id, organization_id, "issued", step),
                    ]
                )
            await s.flush()
            return {"applied": True, "txn_id": txn_id, "insufficient": False, "available": available - amount}

    async def reserve_minutes(
        self,
        organization_id: int,
        workflow_run_id: Optional[int],
        hold_minutes: Any = DEFAULT_HOLD_MINUTES,
        session: Optional[AsyncSession] = None,
    ) -> dict[str, Any]:
        """Hold minutes at call start (2.4).

        Returns {ok, reason, available, reservation_id, minutes}. `reason` is
        None when ok, else `plan_required` / `trial_expired` / `minutes_exhausted`.
        A live (held, unexpired) reservation for the run is returned as is. A
        settled run is refused (`run_already_settled`); a released or expired
        one is re-checked against the balance and re-held. With
        workflow_run_id=None it only checks `available > 0` and holds nothing.
        """
        hold = min(_minutes(hold_minutes), MAX_HOLD_MINUTES)
        if hold <= 0:
            hold = DEFAULT_HOLD_MINUTES
        now = datetime.now(UTC)
        async with self._ledger_session(session) as s:
            await self._lock_account(s, organization_id)
            existing = None
            if workflow_run_id is not None:
                existing = (
                    await s.execute(
                        select(UsageReservationModel).where(
                            UsageReservationModel.workflow_run_id == workflow_run_id
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    if existing.organization_id != organization_id:
                        raise ValueError("workflow run is reserved by another org")
                    if existing.status == "settled":
                        return {
                            "ok": False,
                            "reason": "run_already_settled",
                            "available": ZERO,
                            "reservation_id": None,
                            "minutes": ZERO,
                        }
                    if existing.status == "held" and existing.expires_at > now:
                        return {
                            "ok": True,
                            "reason": None,
                            "available": None,
                            "reservation_id": existing.id,
                            "minutes": existing.minutes,
                        }
            lots, held = await self._balance(s, organization_id, now)
            available = lots - held
            if available <= 0:
                sources = await self._sources(s, organization_id)
                if sources & set(PAID_SOURCES):
                    reason = "minutes_exhausted"
                elif "trial" in sources:
                    reason = "trial_expired"
                elif sources:
                    reason = "minutes_exhausted"
                else:
                    reason = "plan_required"
                return {
                    "ok": False,
                    "reason": reason,
                    "available": max(available, ZERO),
                    "reservation_id": None,
                    "minutes": ZERO,
                }
            if workflow_run_id is None:
                return {
                    "ok": True,
                    "reason": None,
                    "available": available,
                    "reservation_id": None,
                    "minutes": ZERO,
                }
            expires_at = now + timedelta(minutes=float(hold)) + HOLD_GRACE
            if existing is not None:  # released/expired: unique key, so re-hold the row
                reservation = existing
                reservation.minutes = min(available, hold)
                reservation.status = "held"
                reservation.settled_at = None
                reservation.expires_at = expires_at
            else:
                reservation = UsageReservationModel(
                    organization_id=organization_id,
                    workflow_run_id=workflow_run_id,
                    minutes=min(available, hold),
                    status="held",
                    expires_at=expires_at,
                )
                s.add(reservation)
            await s.flush()
            return {
                "ok": True,
                "reason": None,
                "available": available - reservation.minutes,
                "reservation_id": reservation.id,
                "minutes": reservation.minutes,
            }

    async def settle_usage(
        self,
        organization_id: int,
        workflow_run_id: int,
        minutes: Any,
        session: Optional[AsyncSession] = None,
    ) -> dict[str, Any]:
        """Charge a finished run (2.4). Idempotent on `usage:run:{id}`.

        Consumes from live lots, earliest expiry first; a call longer than the
        balance takes what is left and records meta.overage_minutes (forgiven).
        Marks the run's reservation settled. Zero minutes = release.
        Returns {applied, txn_id, consumed, overage_minutes}.
        """
        used = _minutes(minutes)
        if used <= 0:
            await self.release_reservation(organization_id, workflow_run_id, session=session)
            return {"applied": False, "txn_id": None, "consumed": ZERO, "overage_minutes": ZERO}
        now = datetime.now(UTC)
        key = f"usage:run:{workflow_run_id}"
        async with self._ledger_session(session) as s:
            await self._lock_account(s, organization_id)
            # Look first so meta can be written in the insert (rows are insert-only).
            # Safe: the account lock serializes every writer for this org.
            existing = (
                await s.execute(
                    select(LedgerTransactionModel).where(
                        LedgerTransactionModel.idempotency_key == key
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                lots = (
                    (
                        await s.execute(
                            select(LedgerGrantModel)
                            .where(
                                LedgerGrantModel.organization_id == organization_id,
                                *_live_lot(now),
                            )
                            .order_by(
                                LedgerGrantModel.expires_at.asc().nulls_last(),
                                LedgerGrantModel.id,
                            )
                            .with_for_update()
                        )
                    )
                    .scalars()
                    .all()
                )
                left, steps = used, []
                for lot in lots:
                    if left <= 0:
                        break
                    step = min(lot.remaining, left)
                    steps.append((lot, step))
                    left -= step
                txn_id, existing = await self._open_txn(
                    s,
                    organization_id,
                    key,
                    kind="usage",
                    ref_type="workflow_run",
                    ref_id=str(workflow_run_id),
                    meta={
                        "minutes": str(used),
                        "consumed": str(used - left),
                        "overage_minutes": str(left),
                    },
                )
            if existing is not None:
                if existing.organization_id != organization_id:
                    raise ValueError(f"idempotency key {key!r} belongs to another org")
                meta = existing.meta or {}
                return {
                    "applied": False,
                    "txn_id": existing.id,
                    "consumed": Decimal(meta.get("consumed", "0")),
                    "overage_minutes": Decimal(meta.get("overage_minutes", "0")),
                }
            for lot, step in steps:
                lot.remaining -= step
                s.add_all(
                    [
                        self._entry(txn_id, organization_id, "wallet", -step, lot.id),
                        self._entry(txn_id, organization_id, "consumed", step),
                    ]
                )
            await s.flush()
            await s.execute(
                update(UsageReservationModel)
                .where(
                    UsageReservationModel.organization_id == organization_id,
                    UsageReservationModel.workflow_run_id == workflow_run_id,
                    UsageReservationModel.status == "held",
                )
                .values(status="settled", settled_at=now)
            )
            await add_outbox_event(
                s,
                event_type="usage.recorded",
                aggregate_type="workflow_run",
                aggregate_id=workflow_run_id,
                source="api/billing_ledger",
                organization_id=organization_id,
                data={
                    "workflow_run_id": workflow_run_id,
                    "txn_id": txn_id,
                    "minutes": str(used),
                    "consumed_minutes": str(used - left),
                    "overage_minutes": str(left),
                },
            )
            return {
                "applied": True,
                "txn_id": txn_id,
                "consumed": used - left,
                "overage_minutes": left,
            }

    async def release_reservation(
        self,
        organization_id: int,
        workflow_run_id: int,
        session: Optional[AsyncSession] = None,
    ) -> bool:
        """Mark a held reservation released. Returns True if one was released."""
        async with self._ledger_session(session) as s:
            await self._lock_account(s, organization_id)
            result = await s.execute(
                update(UsageReservationModel)
                .where(
                    UsageReservationModel.organization_id == organization_id,
                    UsageReservationModel.workflow_run_id == workflow_run_id,
                    UsageReservationModel.status == "held",
                )
                .values(status="released", settled_at=datetime.now(UTC))
            )
            return result.rowcount > 0

    async def post_expiries(self, now: Optional[datetime] = None, limit: int = 500) -> int:
        """Cron bookkeeping: post `expire:grant:{id}` for lots past expiry.

        `wallet -r`, `expired +r`, remaining -> 0. One transaction per lot.
        Never a correctness dependency (the balance filters by timestamp).
        Returns the number of lots expired.
        """
        now = now or datetime.now(UTC)
        async with self.async_session() as s:
            due = (
                await s.execute(
                    select(LedgerGrantModel.id, LedgerGrantModel.organization_id)
                    .where(
                        LedgerGrantModel.remaining > 0,
                        LedgerGrantModel.revoked_at.is_(None),
                        LedgerGrantModel.expires_at <= now,
                    )
                    .order_by(LedgerGrantModel.expires_at)
                    .limit(limit)
                )
            ).all()
        done = 0
        for grant_id, organization_id in due:
            async with self.async_session() as s:
                await self._lock_account(s, organization_id)
                lot = (
                    await s.execute(
                        select(LedgerGrantModel)
                        .where(LedgerGrantModel.id == grant_id)
                        .with_for_update()
                    )
                ).scalar_one()
                if lot.remaining <= 0:
                    continue
                txn_id, existing = await self._open_txn(
                    s,
                    organization_id,
                    f"expire:grant:{grant_id}",
                    kind="expiry",
                    ref_type="grant",
                    ref_id=str(grant_id),
                )
                if existing is not None:
                    continue
                r = lot.remaining
                s.add_all(
                    [
                        self._entry(txn_id, organization_id, "wallet", -r, grant_id),
                        self._entry(txn_id, organization_id, "expired", r),
                    ]
                )
                lot.remaining = ZERO
                await s.commit()
                done += 1
        return done

    async def get_billing_state(self, organization_id: int) -> dict[str, Any]:
        """Derived status (5.1 + owner decision Q5) and available minutes.

        Status, first match wins: past_due (live sub in dunning); active (live
        sub, ever paid, or a live non-trial lot); trialing (live trial lot);
        read_only. Q5: an org that has ever paid never derives read_only.
        """
        now = datetime.now(UTC)
        async with self.async_session() as s:
            lots_total, held = await self._balance(s, organization_id, now)
            live_sources = set(
                (
                    await s.execute(
                        select(LedgerGrantModel.source)
                        .where(
                            LedgerGrantModel.organization_id == organization_id,
                            *_live_lot(now),
                        )
                        .distinct()
                    )
                )
                .scalars()
                .all()
            )
            sources = await self._sources(s, organization_id)
            next_expiry = (
                await s.execute(
                    select(func.min(LedgerGrantModel.expires_at)).where(
                        LedgerGrantModel.organization_id == organization_id,
                        *_live_lot(now),
                    )
                )
            ).scalar_one()
            sub_status = (
                await s.execute(
                    select(SubscriptionModel.status).where(
                        SubscriptionModel.organization_id == organization_id,
                        SubscriptionModel.status.in_(("active", "past_due")),
                    )
                )
            ).scalar_one_or_none()
        has_paid = bool(sources & set(PAID_SOURCES))
        if sub_status == "past_due":
            status = "past_due"
        elif sub_status == "active" or has_paid or (live_sources - {"trial"}):
            status = "active"
        elif "trial" in live_sources:
            status = "trialing"
        else:
            status = "read_only"
        return {
            "status": status,
            "available": max(lots_total - held, ZERO),
            "minutes_remaining": lots_total,
            "held": held,
            "has_paid": has_paid,
            "next_expiry": next_expiry,
        }

    async def list_ledger_entries(
        self, organization_id: int, cursor: Optional[int] = None, limit: int = 50
    ) -> dict[str, Any]:
        """Wallet entries, newest first (6.1 `GET /ledger`).

        Returns {entries: [{id, created_at, kind, minutes_delta, ref_type,
        ref_id, memo}], next_cursor}. `cursor` is the last entry id seen.
        """
        limit = max(1, min(limit, 200))
        query = (
            select(
                LedgerEntryModel.id,
                LedgerEntryModel.created_at,
                LedgerEntryModel.amount,
                LedgerTransactionModel.kind,
                LedgerTransactionModel.ref_type,
                LedgerTransactionModel.ref_id,
                LedgerTransactionModel.memo,
            )
            .join(LedgerTransactionModel, LedgerTransactionModel.id == LedgerEntryModel.txn_id)
            .where(
                LedgerEntryModel.organization_id == organization_id,
                LedgerEntryModel.account == "wallet",
                LedgerEntryModel.unit == MIN,
            )
            .order_by(LedgerEntryModel.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            query = query.where(LedgerEntryModel.id < cursor)
        async with self.async_session() as s:
            rows = (await s.execute(query)).all()
        entries = [
            {
                "id": r.id,
                "created_at": r.created_at,
                "kind": r.kind,
                "minutes_delta": r.amount,
                "ref_type": r.ref_type,
                "ref_id": r.ref_id,
                "memo": r.memo,
            }
            for r in rows[:limit]
        ]
        return {
            "entries": entries,
            "next_cursor": entries[-1]["id"] if len(rows) > limit else None,
        }
