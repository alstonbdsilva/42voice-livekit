"""Billing feature flags (billing-design.md 8.4): `platform_configurations` key
`billing.flags`, read through a 30 s in-process cache. Defaults are off."""

import time

from loguru import logger

KEY = "billing.flags"
TTL_SECONDS = 30
DEFAULTS = {"ledger_reads": False, "read_only_enforced": False}

_cache: tuple[float, dict] | None = None


def invalidate_flags_cache() -> None:
    global _cache
    _cache = None


async def get_billing_flags() -> dict[str, bool]:
    global _cache
    now = time.monotonic()
    if _cache and now - _cache[0] < TTL_SECONDS:
        return _cache[1]
    from api.db import platform_client as platform_client_mod

    try:
        stored = await platform_client_mod.platform_client.get_platform_config_value(KEY) or {}
    except Exception:
        # Keep serving the last known value; with none, fall back to "off" (old path).
        logger.exception("billing flags read failed")
        return _cache[1] if _cache else dict(DEFAULTS)
    flags = {k: bool(stored.get(k, d)) for k, d in DEFAULTS.items()}
    _cache = (now, flags)
    return flags


async def ledger_reads_enabled() -> bool:
    return (await get_billing_flags())["ledger_reads"]


async def read_only_enforced() -> bool:
    return (await get_billing_flags())["read_only_enforced"]
