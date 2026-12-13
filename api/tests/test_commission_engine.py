"""Partner slice 7: commission engine (partner-design.md 5) against real Postgres.

Rows are committed, so every test uses its own partner/client orgs. `now` is
passed explicitly so months can be closed deterministically.
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import api.services.commission.engine as engine_mod
import api.tasks.commission as task_mod
from api.db.commission_client import CommissionError
from api.db.db_client import DBClient
from api.tests import test_billing_webhooks as wh
from api.tests.test_billing_webhooks import provider  # noqa: F401

NOV = datetime(2026, 11, 10, tzinfo=UTC)
DEC = datetime(2026, 12, 10, tzinfo=UTC)
JAN = datetime(2027, 1, 10, tzinfo=UTC)
FEB = datetime(2027, 2, 10, tzinfo=UTC)
LINKED = datetime(2026, 10, 1, tzinfo=UTC)
FX = {"USD": "0.79", "INR": "0.0094"}


@pytest.fixture
async def db(test_engine, monkeypatch):
    client = DBClient()
    for mod in (engine_mod, task_mod, wh.events_mod):
        monkeypatch.setattr(mod, "db_client", client)
    await client.upsert_billing_setting("commission.fx_rates", FX)
    yield client
    await client.engine.dispose()


async def _sql(db, sql, params=None):
    async with db.async_session() as s:
        r = await s.execute(text(sql), params or {})
        rows = r.fetchall() if r.returns_rows else None
        await s.commit()
        return rows


async def _org(db, org_type="customer", partner=None, linked=LINKED):
    return (await _sql(
        db,
        "INSERT INTO organizations (provider_id, org_type, partner_org_id, partner_linked_at) "
        "VALUES (:p, :t, :po, :l) RETURNING id",
        {"p": f"ce-{uuid.uuid4().hex}", "t": org_type, "po": partner, "l": linked if partner else None},
    ))[0][0]


async def _partner(db, clients=1):
    p = await _org(db, "partner")
    return p, [await _org(db, partner=p) for _ in range(clients)]


async def _pay(db, org, amount, *, currency="GBP", kind="subscription_initial", paid_at=NOV,
               status="succeeded", livemode=True, tax=0, plan_id=None):
    pid = uuid.uuid4()
    await _sql(
        db,
        "INSERT INTO payments (id, organization_id, provider, livemode, kind, amount_minor, tax_minor, "
        "currency, status, paid_at, plan_id) VALUES (:id, :o, 'manual', :lm, :k, :a, :t, :c, :s, :pa, :pl)",
        {"id": pid, "o": org, "lm": livemode, "k": kind, "a": amount, "t": tax, "c": currency,
         "s": status, "pa": paid_at, "pl": plan_id},
    )
    return pid


async def _set_status(db, pid, status):
    await _sql(db, "UPDATE payments SET status = :s WHERE id = :id", {"s": status, "id": pid})


async def _accruals(db, partner):
    return await _sql(
        db,
        "SELECT kind, category, period, currency, net_minor, commission_minor, statement_id, "
        "voided_at, idempotency_key FROM commission_accruals WHERE partner_org_id = :p ORDER BY id",
        {"p": partner},
    )


# ------------------------------------------------------------------ sweep
async def test_sweep_twice_same_rows_and_filters(db):
    partner, (client,) = await _partner(db)
    other_partner_own = await _pay(db, partner, 5000)  # D12: partner's own purchase
    unlinked = await _org(db)
    await _pay(db, unlinked, 5000)
    await _pay(db, client, 5000, paid_at=datetime(2026, 9, 1, tzinfo=UTC))  # before link
    await _pay(db, client, 5000, livemode=False)  # test mode
    await _pay(db, client, 5000, kind="migration")
    await _pay(db, client, 5000, status="pending")
    good = await _pay(db, client, 12000, tax=2000, kind="pack")

    await engine_mod.accrue(partner, now=NOV)
    first = await _accruals(db, partner)
    await engine_mod.accrue(now=NOV)
    await engine_mod.accrue(partner, now=NOV)
    assert await _accruals(db, partner) == first
    assert [(r.kind, r.category, r.period, r.net_minor, r.idempotency_key) for r in first] == [
        ("earn", "topup", "2026-11", 12000, f"earn:{good}")  # tax is on top of amount_minor
    ]
    assert other_partner_own


async def test_plan_category_overrides_kind(db):
    partner, (client,) = await _partner(db)
    plan = (await _sql(
        db,
        "INSERT INTO plans (name, minutes, validity_days, price_usd_cents, kind, interval, "
        "commission_category) VALUES ('IN pack', 100, 30, 100, 'pack', 'one_time', 'package') RETURNING id",
    ))[0][0]
    await _pay(db, client, 10000, kind="pack", plan_id=plan)
    await engine_mod.accrue(partner, now=NOV)
    assert [r.category for r in await _accruals(db, partner)] == ["package"]


# ------------------------------------------------------------------ tiers
@pytest.mark.parametrize(
    "amount,tier,bps",
    [(199999, "Bronze", 1500), (200000, "Silver", 2000), (1000000, "Gold", 2500)],
)
async def test_tier_boundaries(db, amount, tier, bps):
    partner, (a, b) = await _partner(db, 2)
    await _pay(db, a, amount - 1000)
    await _pay(db, b, 1000, kind="pack")  # both categories count toward the tier (D7)
    st = await engine_mod.close(partner, "2026-11", actor=1, now=DEC)
    assert (st.tier_name, st.revenue_gbp_minor, st.package_rate_bps) == (tier, amount, bps)
    gbp = st.totals["GBP"]
    topup_bps = {"Bronze": 1000, "Silver": 1200, "Gold": 1500}[tier]
    assert gbp["earned"] == round((amount - 1000) * bps / 10000) + round(1000 * topup_bps / 10000)
    assert gbp["payable"] == gbp["earned"]


async def test_mixed_gbp_inr_month_pays_per_currency(db):
    partner, (uk, india) = await _partner(db, 2)
    await _pay(db, uk, 100000)  # GBP 1,000.00
    await _pay(db, india, 11000000, currency="INR", kind="pack")  # INR 110,000.00 -> GBP 1,034.00
    p = await engine_mod.preview(partner, "2026-11", now=DEC)
    assert (p["revenue_gbp_minor"], p["tier_name"]) == (203400, "Silver")
    st = await engine_mod.close(partner, "2026-11", actor=1, now=DEC)
    assert st.revenue_gbp_minor == 203400 and st.tier_name == "Silver"
    assert st.totals["GBP"]["earned"] == 20000  # 20% package, GBP
    assert st.totals["INR"]["earned"] == 1320000  # 12% topup, INR
    assert st.fx_rates == FX
    # preview equals what close produced
    assert {k: p[k] for k in ("tier_name", "package_rate_bps", "topup_rate_bps", "totals")} == {
        "tier_name": st.tier_name, "package_rate_bps": st.package_rate_bps,
        "topup_rate_bps": st.topup_rate_bps, "totals": st.totals,
    }
    lines = await db.list_commission_statement_lines(st.id)
    assert sorted((l.currency, l.gbp_minor, l.rate_bps, l.commission_minor) for l in lines) == [
        ("GBP", 100000, 2000, 20000), ("INR", 103400, 1200, 1320000),
    ]


async def test_override_one_category_only(db):
    partner, (client,) = await _partner(db)
    await _sql(db, "UPDATE organizations SET commission_package_bps_override = 3000 WHERE id = :p",
               {"p": partner})
    await _pay(db, client, 10000)
    await _pay(db, client, 10000, kind="auto_topup")
    st = await engine_mod.close(partner, "2026-11", actor=1, now=DEC)
    assert (st.package_rate_bps, st.topup_rate_bps, st.override_applied) == (3000, 1000, True)
    assert st.totals["GBP"]["earned"] == 3000 + 1000


# ------------------------------------------------------------------ close
async def test_missing_fx_blocks_close_and_writes_nothing(db):
    partner, (client,) = await _partner(db)
    await _pay(db, client, 10000)
    await _pay(db, client, 10000, currency="EUR")
    with pytest.raises(CommissionError) as e:
        await engine_mod.close(partner, "2026-11", actor=1, now=DEC)
    assert (e.value.status, e.value.code) == (409, "fx_rate_missing")
    assert await db.list_commission_statements(partner) == []
    assert all(r.statement_id is None for r in await _accruals(db, partner))
    assert (await engine_mod.preview(partner, "2026-11", now=DEC))["fx_missing"] == ["EUR"]


async def test_double_close_period_rules_and_immutability(db):
    partner, (client,) = await _partner(db)
    await _pay(db, client, 10000)
    with pytest.raises(CommissionError) as e:
        await engine_mod.close(partner, "2026-12", actor=1, now=DEC)
    assert e.value.code == "period_not_over"
    assert await engine_mod.close(partner, "2026-10", actor=1, now=DEC) is None  # no rows, nothing written
    first = await engine_mod.close(partner, "2026-11", actor=1, now=DEC)
    again = await engine_mod.close(partner, "2026-11", actor=2, now=JAN)
    assert again.id == first.id and again.closed_by == 1
    with pytest.raises(CommissionError) as e:
        await engine_mod.close(partner, "2026-10", actor=1, now=JAN)
    assert e.value.code == "period_out_of_order"
    for sql in (
        "UPDATE commission_statements SET revenue_gbp_minor = 1 WHERE id = :i",
        "DELETE FROM commission_statements WHERE id = :i",
        "UPDATE commission_accruals SET commission_minor = 1 WHERE statement_id = :i",
        "DELETE FROM commission_accruals WHERE statement_id = :i",
    ):
        with pytest.raises(DBAPIError):
            await _sql(db, sql, {"i": first.id})


async def test_dispute_after_close_claws_back_then_reinstates(db):
    partner, (client,) = await _partner(db)
    pid = await _pay(db, client, 10000)
    nov = await engine_mod.close(partner, "2026-11", actor=1, now=DEC)
    assert nov.totals["GBP"]["earned"] == 1500

    await _set_status(db, pid, "needs_review")  # dispute opened in December
    await engine_mod.accrue(now=DEC)
    await engine_mod.accrue(now=DEC)
    rows = [r for r in await _accruals(db, partner) if r.kind != "earn"]
    assert [(r.kind, r.period, r.commission_minor) for r in rows] == [("clawback", "2026-12", -1500)]

    await _set_status(db, pid, "succeeded")  # dispute won
    await engine_mod.accrue(partner, now=DEC)
    dec = await engine_mod.close(partner, "2026-12", actor=1, now=JAN)
    t = dec.totals["GBP"]
    assert (t["earned"], t["clawed_back"], t["reinstated"], t["payable"]) == (0, -1500, 1500, 0)
    assert dec.revenue_gbp_minor == 0  # clawbacks do not change tier revenue


async def test_held_earn_lands_on_next_statement(db):
    partner, (client,) = await _partner(db)
    held = await _pay(db, client, 20000)
    await _pay(db, client, 10000)
    await engine_mod.accrue(partner, now=NOV)
    await _set_status(db, held, "needs_review")  # disputed before the close

    nov = await engine_mod.close(partner, "2026-11", actor=1, now=DEC)
    assert nov.totals["GBP"]["package_net"] == 10000
    await _set_status(db, held, "succeeded")  # cleared in December
    dec = await engine_mod.close(partner, "2026-12", actor=1, now=JAN)
    assert dec.totals["GBP"]["package_net"] == 20000
    lines = await db.list_commission_statement_lines(dec.id)
    assert [(l.period, l.payment_id) for l in lines] == [("2026-11", held)]


async def test_refunded_unstatemented_earn_is_voided(db):
    partner, (client,) = await _partner(db)
    pid = await _pay(db, client, 10000)
    await engine_mod.accrue(partner, now=NOV)
    await _set_status(db, pid, "refunded")
    await engine_mod.accrue(partner, now=NOV)
    (row,) = await _accruals(db, partner)
    assert row.voided_at is not None
    assert await engine_mod.close(partner, "2026-11", actor=1, now=DEC) is None


async def test_mark_paid_idempotent_and_carries_negative(db):
    partner, (client,) = await _partner(db)
    pid = await _pay(db, client, 10000)
    nov = await engine_mod.close(partner, "2026-11", actor=1, now=DEC)
    paid = await engine_mod.mark_paid(nov.id, 7, "BACS-1", "first")
    again = await engine_mod.mark_paid(nov.id, 8, "BACS-2")
    assert (paid.status, again.paid_reference, again.paid_by) == ("paid", "BACS-1", 7)

    await _set_status(db, pid, "refunded")  # gateway-dashboard refund after payout
    await engine_mod.accrue(now=DEC)  # hourly sweep in December
    dec = await engine_mod.close(partner, "2026-12", actor=1, now=JAN)
    assert dec.totals["GBP"]["payable"] == -1500
    await engine_mod.mark_paid(dec.id, 7, "settled")
    await engine_mod.mark_paid(dec.id, 7, "settled")
    carry = [r for r in await _accruals(db, partner) if r.kind == "adjustment"]
    assert [(r.period, r.commission_minor, r.idempotency_key) for r in carry] == [
        ("2027-01", -1500, f"carry:{dec.id}:GBP")
    ]
    jan = await engine_mod.close(partner, "2027-01", actor=1, now=FEB)
    assert jan.totals["GBP"]["payable"] == -1500
    with pytest.raises(CommissionError):
        await engine_mod.mark_paid(10**9, 7, "x")


async def test_close_all(db):
    p1, (c1,) = await _partner(db)
    p2, (c2,) = await _partner(db)
    await _pay(db, c1, 10000)
    await _pay(db, c2, 10000, currency="EUR")
    res = {r["partner_org_id"]: r for r in await engine_mod.close_all("2026-11", actor=1, now=DEC)}
    assert res[p1]["statement_id"] and res[p1]["error"] is None
    assert res[p2] == {"partner_org_id": p2, "statement_id": None, "error": "fx_rate_missing"}


# ------------------------------------------------------------- webhook hook
async def _partner_webhook_payment(db):
    org, plan, price = await wh._setup(db, amount=1000, currency="USD")
    partner = await _org(db, "partner")
    await _sql(db, "UPDATE organizations SET partner_org_id = :p, partner_linked_at = :l WHERE id = :o",
               {"p": partner, "l": LINKED, "o": org})
    order = await wh._payment(db, org, plan, price)
    return partner, order


async def test_webhook_enqueues_sweep_for_partner_client(db, provider, monkeypatch):  # noqa: F811
    import api.tasks.arq as arq_mod

    calls = []

    async def fake_enqueue(name, *a, **kw):
        calls.append(name)

    monkeypatch.setattr(arq_mod, "enqueue_job", fake_enqueue)
    partner, order = await _partner_webhook_payment(db)
    assert await wh.events_mod.process_webhook_event(await wh._store(db, [wh._paid(order)])) == "processed"
    assert calls == ["commission_sweep"]

    monkeypatch.setenv("COMMISSION_INCLUDE_TEST_PAYMENTS", "true")  # fake provider is test mode
    await task_mod.commission_sweep(None)
    assert [r.idempotency_key for r in await _accruals(db, partner)] == [f"earn:{order}"]

    # a non-partner payment enqueues nothing
    org, plan, price = await wh._setup(db)
    other = await wh._payment(db, org, plan, price)
    await wh.events_mod.process_webhook_event(await wh._store(db, [wh._paid(other)]))
    assert calls == ["commission_sweep"]


async def test_webhook_job_succeeds_when_sweep_raises(db, provider, monkeypatch):  # noqa: F811
    import api.tasks.arq as arq_mod

    async def boom(*a, **kw):
        raise RuntimeError("redis down")

    monkeypatch.setattr(arq_mod, "enqueue_job", boom)
    _, order = await _partner_webhook_payment(db)
    assert await wh.events_mod.process_webhook_event(await wh._store(db, [wh._paid(order)])) == "processed"

    monkeypatch.setattr(engine_mod, "accrue", boom)
    assert await task_mod.commission_sweep(None) == {}
