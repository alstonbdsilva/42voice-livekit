"""Country -> currency / gateway resolution and the region-arbitrage rule
(billing-design.md 6.4). Pure functions; the route does the I/O."""

from typing import Optional

from fastapi import Request

from api.constants import (
    BILLING_COUNTRY_HEADER,
    BILLING_DEFAULT_COUNTRY,
    BILLING_DEV_COUNTRY,
    ENVIRONMENT,
)
from api.services.auth.session import auth_error

# Used until a super admin saves `billing.regions`; unlisted countries are USD.
DEFAULT_REGIONS: dict[str, list[str]] = {"INR": ["IN"]}
_UNKNOWN = {"XX", "T1"}


def _valid(value: str) -> Optional[str]:
    value = (value or "").strip().upper()
    return value if len(value) == 2 and value.isalpha() and value not in _UNKNOWN else None


def ip_country(request: Request) -> Optional[str]:
    """Country from the trusted header, None if unset/unknown/malformed.

    Only read when BILLING_COUNTRY_HEADER is set: the header is forgeable
    unless a proxy such as Cloudflare overwrites it. BILLING_DEV_COUNTRY is a
    fallback for local/test/development only.
    """
    if BILLING_COUNTRY_HEADER and (c := _valid(request.headers.get(BILLING_COUNTRY_HEADER) or "")):
        return c
    if ENVIRONMENT in ("local", "test", "development"):
        return _valid(BILLING_DEV_COUNTRY)
    return None


def currency_for_country(country: str, regions: Optional[dict] = None) -> str:
    for currency, countries in (regions or DEFAULT_REGIONS).items():
        if country.upper() in {c.upper() for c in countries}:
            return currency.upper()
    return "USD"


def entity_for_country(country: str) -> tuple[str, str]:
    """(entity, provider): India -> Razorpay, everything else -> Stripe."""
    return ("in", "razorpay") if country.upper() == "IN" else ("uk", "stripe")


def _agrees(ip: str, target: str) -> bool:
    return (target.upper() == "IN") == (ip == "IN")


def resolve_region(request: Request, account, regions: Optional[dict] = None) -> dict:
    """The org's display/billing region: account country, else IP, else default."""
    ip = ip_country(request)
    # An unbound saved country only counts while it still agrees with the IP.
    if (
        account is not None
        and account.country
        and (account.bound_at is not None or (ip is not None and _agrees(ip, account.country)))
    ):
        country, source = account.country.upper(), "account"
    elif ip is not None:
        country, source = ip, "ip"
    else:
        # Unverified location never gets India pricing.
        country, source = (BILLING_DEFAULT_COUNTRY or "US").upper(), "default"
        if country == "IN":
            country = "US"
    entity, provider = entity_for_country(country)
    return {
        "country": country,
        "country_source": source,
        "currency": currency_for_country(country, regions),
        "entity": entity,
        "provider": provider,
        "detected_country": ip_country(request),
    }


def enforce_binding(request: Request, target: str) -> None:
    """Strict geo pricing: only people in India bind India (INR); people in
    India bind nothing else. Other countries may pick any non-IN country.
    409 country_unverified when the IP country is unknown (fail closed)."""
    ip = ip_country(request)
    if ip is None:
        raise auth_error(
            409,
            "country_unverified",
            "We could not verify your location, so billing cannot be set up yet.",
        )
    if not _agrees(ip, target):
        raise auth_error(
            409,
            "region_mismatch",
            "Billing country does not match your location.",
            allowed_country=ip,
        )
