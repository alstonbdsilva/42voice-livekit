"""Geo/catalog/profile routes (billing slice 6), DB-backed."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request

from api.db.models import PlanModel, PlanSettingModel
from api.routes import billing as routes
from api.schemas.billing import BillingProfileRequest
from api.services.billing import geo


def _req(country=None):
    headers = [(b"cf-ipcountry", country.encode())] if country else []
    return Request({"type": "http", "headers": headers, "client": ("1.1.1.1", 1)})


@pytest.fixture(autouse=True)
def _header(monkeypatch):
    monkeypatch.setattr(geo, "BILLING_COUNTRY_HEADER", "CF-IPCountry")
    monkeypatch.setattr(geo, "BILLING_DEFAULT_COUNTRY", "US")


async def _user(db, tag):
    u, _ = await db.get_or_create_user_by_provider_id(f"u-{tag}-{uuid.uuid4().hex[:8]}")
    org, _ = await db.get_or_create_organization_by_provider_id(
        f"o-{tag}-{uuid.uuid4().hex[:8]}", u.id
    )
    return SimpleNamespace(selected_organization_id=org.id)


async def _plan(db, name, kind, prices):
    async with db.async_session() as s:
        p = PlanModel(
            name=name,
            minutes=100,
            price_usd_cents=1000,
            kind=kind,
            interval="one_time" if kind == "pack" else "month",
        )
        s.add(p)
        await s.flush()
        pid = p.id
    await db.set_plan_prices(pid, [{"currency": c, "amount_minor": a} for c, a in prices])
    return pid


@pytest.mark.parametrize(
    "ip,default,expected",
    [
        ("IN", "US", ("IN", "ip", "INR", "razorpay")),
        ("GB", "US", ("GB", "ip", "USD", "stripe")),
        (None, "US", ("US", "default", "USD", "stripe")),
        ("XX", "IN", ("US", "default", "USD", "stripe")),  # unverified never gets INR
        ("T1", "US", ("US", "default", "USD", "stripe")),
    ],
)
def test_resolve_region(monkeypatch, ip, default, expected):
    monkeypatch.setattr(geo, "BILLING_DEFAULT_COUNTRY", default)
    r = geo.resolve_region(_req(ip), None)
    assert (r["country"], r["country_source"], r["currency"], r["provider"]) == expected


def test_header_ignored_when_not_configured(monkeypatch):
    monkeypatch.setattr(geo, "BILLING_COUNTRY_HEADER", "")
    assert geo.ip_country(_req("IN")) is None


@pytest.mark.asyncio
async def test_catalog_india_and_usd(db_session):
    pack = await _plan(db_session, "Pack-geo", "pack", [("USD", 1000), ("INR", 80000)])
    sub = await _plan(db_session, "Sub-geo", "subscription", [("USD", 2000), ("INR", 160000)])
    usd_only = await _plan(db_session, "UsdOnly-geo", "pack", [("USD", 500)])
    user = await _user(db_session, "cat")

    inr = await routes.get_plans(_req("IN"), user)
    got = {p["plan_id"]: p for p in inr["plans"]}
    assert inr["currency"] == "INR" and pack in got
    assert sub not in got  # India: no subscriptions
    assert usd_only not in got  # INR never falls back to USD
    assert {p["price"]["currency"] for p in inr["plans"]} == {"INR"}
    assert got[pack]["price"] == {"amount_minor": 80000, "currency": "INR"}

    usd = await routes.get_plans(_req("GB"), user)
    got = {p["plan_id"]: p for p in usd["plans"]}
    assert {pack, sub, usd_only} <= set(got)
    assert {p["price"]["currency"] for p in usd["plans"]} == {"USD"}


@pytest.mark.asyncio
async def test_catalog_stripe_usd_fallback(db_session):
    eur = await _plan(db_session, "Eur-geo", "pack", [("USD", 1000), ("EUR", 900)])
    usd_only = await _plan(db_session, "UsdOnly2-geo", "pack", [("USD", 500)])
    async with db_session.async_session() as s:
        await s.merge(PlanSettingModel(key="billing.regions", value={"EUR": ["DE"]}))
    user = await _user(db_session, "eur")
    de = await routes.get_plans(_req("DE"), user)
    got = {p["plan_id"]: p["price"]["currency"] for p in de["plans"]}
    assert de["currency"] == "EUR"
    assert got[eur] == "EUR" and got[usd_only] == "USD"


@pytest.mark.asyncio
async def test_profile_binding_and_arbitrage(db_session):
    user = await _user(db_session, "prof")
    ok = await routes.put_profile(
        BillingProfileRequest(country="in", name="Acme"), _req("IN"), user
    )
    assert (ok["country"], ok["currency"], ok["provider"]) == ("IN", "INR", "razorpay")

    user2 = await _user(db_session, "prof2")
    with pytest.raises(HTTPException) as e:  # IP GB, billing IN
        await routes.put_profile(BillingProfileRequest(country="IN"), _req("GB"), user2)
    assert e.value.status_code == 409
    assert e.value.detail["code"] == "region_mismatch"
    assert e.value.detail["allowed_country"] == "GB"
    # unknown / missing country fails closed, even for non-IN targets
    for req in (_req(None), _req("XX"), _req("T1")):
        with pytest.raises(HTTPException) as e:
            await routes.put_profile(BillingProfileRequest(country="US"), req, user2)
        assert (e.value.status_code, e.value.detail["code"]) == (409, "country_unverified")
    # non-India visitor may pick any non-IN country
    user3 = await _user(db_session, "prof3")
    await routes.put_profile(BillingProfileRequest(country="US"), _req("GB"), user3)
    # India visitor may not pick a non-IN country
    user4 = await _user(db_session, "prof4")
    with pytest.raises(HTTPException) as e:
        await routes.put_profile(BillingProfileRequest(country="US"), _req("IN"), user4)
    assert e.value.detail["code"] == "region_mismatch"
    assert e.value.detail["allowed_country"] == "IN"

    # bound: currency change is locked, state reports it
    await db_session.update_billing_account(
        user.selected_organization_id, bound_at=datetime.now(UTC)
    )
    with pytest.raises(HTTPException) as e:
        await routes.put_profile(BillingProfileRequest(country="US"), _req("IN"), user)
    assert e.value.detail["code"] == "country_locked"
    st = await routes.get_state(_req("IN"), user)
    assert st["country_locked"] is True and st["currency"] == "INR"


@pytest.mark.asyncio
async def test_profile_is_org_scoped(db_session):
    a, b = await _user(db_session, "orga"), await _user(db_session, "orgb")
    await routes.put_profile(
        BillingProfileRequest(country="IN", name="A Co", tax_id="T1"), _req("IN"), a
    )
    await routes.put_profile(BillingProfileRequest(country="US", name="B Co"), _req("US"), b)
    acc_a = await db_session.get_billing_account(a.selected_organization_id)
    acc_b = await db_session.get_billing_account(b.selected_organization_id)
    assert (acc_a.billing_name, acc_a.country, acc_a.tax_id) == ("A Co", "IN", "T1")
    assert (acc_b.billing_name, acc_b.country, acc_b.tax_id) == ("B Co", "US", None)
    st = await routes.get_state(_req("US"), b)
    assert st["country"] == "US" and st["detected_country"] == "US" and st["provider"] == "stripe"


def test_dev_country_override_only_outside_production(monkeypatch):
    monkeypatch.setattr(geo, "BILLING_DEV_COUNTRY", "IN")
    monkeypatch.setattr(geo, "ENVIRONMENT", "test")
    assert geo.ip_country(_req(None)) == "IN"
    assert geo.ip_country(_req("GB")) == "GB"  # real header wins
    monkeypatch.setattr(geo, "ENVIRONMENT", "production")
    assert geo.ip_country(_req(None)) is None
