"""Partner slice 1: schema CHECKs, immutability triggers, tier seeds (v42_019).

The alembic up/down/up round trip is run against a throwaway DB by hand (see slice notes).
"""

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError


async def _org(s, org_type="customer", partner_org_id=None):
    return (
        await s.execute(
            text(
                "INSERT INTO organizations (provider_id, org_type, partner_org_id) "
                "VALUES (:p, :t, :po) RETURNING id"
            ),
            {"p": f"ps-{uuid.uuid4().hex}", "t": org_type, "po": partner_org_id},
        )
    ).scalar_one()


async def _statement(s, partner_id, period="2026-01"):
    return (
        await s.execute(
            text(
                "INSERT INTO commission_statements (partner_org_id, period, tier_name, "
                "revenue_gbp_minor, package_rate_bps, topup_rate_bps, tiers, fx_rates, totals) "
                "VALUES (:p, :per, 'Bronze', 0, 1500, 1000, '[]', '{}', '{}') RETURNING id"
            ),
            {"p": partner_id, "per": period},
        )
    ).scalar_one()


async def _accrual(s, partner_id, client_id, statement_id, key=None):
    return (
        await s.execute(
            text(
                "INSERT INTO commission_accruals (partner_org_id, client_org_id, kind, category, "
                "period, currency, statement_id, idempotency_key) "
                "VALUES (:p, :c, 'earn', 'package', '2026-01', 'GBP', :s, :k) RETURNING id"
            ),
            {"p": partner_id, "c": client_id, "s": statement_id, "k": key or uuid.uuid4().hex},
        )
    ).scalar_one()


async def _rejected(s, sql, params=None):
    with pytest.raises((DBAPIError, IntegrityError)):
        async with s.begin_nested():
            await s.execute(text(sql), params or {})


async def test_default_tiers_seeded(async_session):
    raw = (
        await async_session.execute(
            text("SELECT value FROM plan_settings WHERE key = 'commission.tiers'")
        )
    ).scalar_one()
    tiers = json.loads(raw) if isinstance(raw, str) else raw
    assert [(t["name"], t["min_gbp_minor"], t["package_bps"], t["topup_bps"]) for t in tiers] == [
        ("Bronze", 0, 1500, 1000),
        ("Silver", 200000, 2000, 1200),
        ("Gold", 1000000, 2500, 1500),
    ]


async def test_partner_link_checks(async_session):
    s = async_session
    partner = await _org(s, org_type="partner")
    client = await _org(s, partner_org_id=partner)  # valid link
    assert client
    await _rejected(s, "UPDATE organizations SET partner_org_id = id WHERE id = :i", {"i": client})
    other_partner = await _org(s, org_type="partner")
    await _rejected(
        s,
        "UPDATE organizations SET partner_org_id = :p WHERE id = :i",
        {"p": partner, "i": other_partner},  # a partner org can never be a client
    )
    await _rejected(
        s, "UPDATE organizations SET commission_topup_bps_override = 10001 WHERE id = :i", {"i": client}
    )
    await _rejected(
        s, "UPDATE organizations SET commission_package_bps_override = -1 WHERE id = :i", {"i": client}
    )
    await s.execute(
        text("UPDATE organizations SET commission_package_bps_override = 0 WHERE id = :i"), {"i": client}
    )


async def test_partner_with_clients_cannot_be_deleted(async_session):
    s = async_session
    partner = await _org(s, org_type="partner")
    await _org(s, partner_org_id=partner)
    await _rejected(s, "DELETE FROM organizations WHERE id = :i", {"i": partner})


async def test_closed_statement_and_lines_immutable(async_session):
    s = async_session
    partner = await _org(s, org_type="partner")
    client = await _org(s, partner_org_id=partner)
    sid = await _statement(s, partner)
    aid = await _accrual(s, partner, client, sid)

    await _rejected(s, "DELETE FROM commission_statements WHERE id = :i", {"i": sid})
    await _rejected(s, "UPDATE commission_statements SET tier_name = 'Gold' WHERE id = :i", {"i": sid})
    await _rejected(
        s,
        "UPDATE commission_statements SET status = 'paid', tier_name = 'Gold' WHERE id = :i",
        {"i": sid},
    )
    await _rejected(s, "UPDATE commission_accruals SET memo = 'x' WHERE id = :i", {"i": aid})
    await _rejected(s, "DELETE FROM commission_accruals WHERE id = :i", {"i": aid})

    # closed -> paid touching only paid_* is the one allowed edit; then paid is final.
    await s.execute(
        text(
            "UPDATE commission_statements SET status='paid', paid_at=now(), paid_reference='r1' "
            "WHERE id = :i"
        ),
        {"i": sid},
    )
    await _rejected(
        s, "UPDATE commission_statements SET paid_reference = 'r2' WHERE id = :i", {"i": sid}
    )


async def test_unstatemented_accrual_is_editable(async_session):
    s = async_session
    partner = await _org(s, org_type="partner")
    client = await _org(s, partner_org_id=partner)
    aid = await _accrual(s, partner, client, None)
    await s.execute(text("UPDATE commission_accruals SET memo = 'ok' WHERE id = :i"), {"i": aid})
    await s.execute(text("DELETE FROM commission_accruals WHERE id = :i"), {"i": aid})


async def test_accrual_idempotency_key_unique(async_session):
    s = async_session
    partner = await _org(s, org_type="partner")
    client = await _org(s, partner_org_id=partner)
    await _accrual(s, partner, client, None, key="earn:dup")
    with pytest.raises(IntegrityError):
        async with s.begin_nested():
            await _accrual(s, partner, client, None, key="earn:dup")
