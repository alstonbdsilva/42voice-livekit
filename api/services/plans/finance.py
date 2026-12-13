"""The super admin's money view: what was sold, and what the calls cost us.

Revenue is real (paid plan purchases). Provider cost is an estimate: the usage
each run recorded, multiplied by the provider rate card. A model or route the
rate card does not price is reported as unpriced, never counted as free.
"""

import math
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any, Iterable, Mapping

from api.db import db_client
from api.enums import WorkflowRunMode

PERIODS = (3, 6, 12)
COST_SERVICES = ("llm", "realtime", "stt", "tts", "telephony")

_NOT_CARRIER_MODES = {
    WorkflowRunMode.WEBRTC.value,
    WorkflowRunMode.SMALLWEBRTC.value,
    WorkflowRunMode.TEXTCHAT.value,
}
_DATE_SUFFIX = re.compile(r"-\d{4}-\d{2}-\d{2}$")


# --------------------------------------------------------------------- run cost
def _num(value: Any) -> float:
    return float(value) if value is not None else 0.0


def _plain_model(model: Any) -> str:
    """Model name without a vendor path or a dated snapshot suffix."""
    name = str(model or "").removeprefix("models/")
    return _DATE_SUFFIX.sub("", name)


def _find_rate(
    rates: Iterable[Mapping[str, Any]], service: str, provider: str | None, model: str
) -> Mapping[str, Any] | None:
    wanted = {str(model or ""), _plain_model(model)}
    # Deepgram's Aura voices are billed alike: "aura-2-helena-en" is "aura-2".
    if service == "tts" and str(model).startswith("aura-2-"):
        wanted.add("aura-2")
    for rate in rates:
        if (
            rate["service_type"] == service
            and rate["model"] in wanted
            and (not provider or rate["provider"] == provider)
        ):
            return rate
    return None


def _tokens_cost(rate: Mapping[str, Any], usage: Mapping[str, Any]) -> float:
    return (
        _num(usage.get("prompt_tokens")) * _num(rate.get("input_usd_per_1m"))
        + _num(usage.get("completion_tokens")) * _num(rate.get("output_usd_per_1m"))
    ) / 1_000_000


def _realtime_tokens_cost(rate: Mapping[str, Any], usage: Mapping[str, Any]) -> float:
    """Audio, text and cached tokens each at their own price.

    A price the card does not have falls back to the dearer one (uncached, or
    audio), so a gap overstates the cost rather than hiding it.
    """
    prompt = _num(usage.get("prompt_tokens"))
    completion = _num(usage.get("completion_tokens"))
    # Without an audio split everything counts as audio.
    reported_in = usage.get("input_audio_tokens")
    reported_out = usage.get("output_audio_tokens")
    audio_in = prompt if reported_in is None else min(_num(reported_in), prompt)
    audio_out = completion if reported_out is None else min(_num(reported_out), completion)
    text_in = prompt - audio_in
    # Cached tokens are part of the input counts, not extra to them.
    cached = _num(usage.get("cache_read_input_tokens"))
    cached_audio = min(_num(usage.get("cache_read_input_audio_tokens")), audio_in)
    cached_text = min(max(cached - cached_audio, 0.0), text_in)

    def price(name: str, fallback: float) -> float:
        value = rate.get(name)
        return fallback if value is None else float(value)

    audio_price = _num(rate.get("input_usd_per_1m"))
    audio_out_price = _num(rate.get("output_usd_per_1m"))
    text_price = price("text_input_usd_per_1m", audio_price)
    return (
        (audio_in - cached_audio) * audio_price
        + cached_audio * price("cached_input_usd_per_1m", audio_price)
        + (text_in - cached_text) * text_price
        + cached_text * price("text_cached_input_usd_per_1m", text_price)
        + audio_out * audio_out_price
        + (completion - audio_out) * price("text_output_usd_per_1m", audio_out_price)
    ) / 1_000_000


def _entries(usage: Mapping[str, Any], key: str) -> list[tuple[str, Any]]:
    """Usage buckets are keyed "processor|||model"."""
    return [(k.split("|||")[-1], v) for k, v in (usage.get(key) or {}).items()]


def _telephony_routes(inbound: bool, number: Any) -> list[str]:
    """Rate card names to try for this call, most specific first."""
    raw = str(number or "").strip()
    digits = re.sub(r"\D", "", raw)
    international = raw.startswith("+")
    routes: list[str] = []
    if digits.startswith("91") and (international or len(digits) == 12):
        if not inbound:
            mobile = len(digits) > 2 and digits[2] in "6789"
            routes.append(f"india_outbound_{'mobile' if mobile else 'landline'}")
    elif digits.startswith("1") and len(digits) == 11:
        routes.append("us_inbound_local" if inbound else "us_outbound")
    return routes + ["inbound" if inbound else "outbound", "default"]


def run_cost(
    run: Mapping[str, Any], rates: list[Mapping[str, Any]]
) -> tuple[dict[str, float], set[str], bool]:
    """Estimated USD per service for one run, and what it leaves out.

    Returns the costs, the models or routes the rate card has no price for, and
    whether the run recorded no token usage for its realtime model.
    """
    usage = run.get("usage_info") or {}
    config = run.get("runtime_configuration") or {}
    seconds = _num(usage.get("call_duration_seconds"))
    minutes = seconds / 60.0
    cost: dict[str, float] = defaultdict(float)
    unpriced: set[str] = set()

    def miss(service: str, provider: Any, model: Any) -> None:
        unpriced.add(f"{service}: {provider or 'unknown'} / {model or 'unknown'}")

    realtime_model = config.get("realtime_model")
    realtime_provider = config.get("realtime_provider")
    realtime_seen = False
    unrecorded = False

    for model, tokens in _entries(usage, "llm"):
        if realtime_model and _plain_model(model) == _plain_model(realtime_model):
            realtime_seen = True
            rate = _find_rate(rates, "realtime", realtime_provider, model)
            if rate is None:
                miss("realtime", realtime_provider, model)
            elif rate.get("input_usd_per_1m") is not None:
                cost["realtime"] += _realtime_tokens_cost(rate, tokens)
            else:
                cost["realtime"] += minutes * _num(rate.get("usd_per_minute"))
            continue
        provider = config.get("llm_provider")
        rate = _find_rate(rates, "llm", provider, model)
        if rate is None:
            miss("llm", provider, model)
        else:
            cost["llm"] += _tokens_cost(rate, tokens)

    if realtime_model and not realtime_seen and seconds > 0:
        rate = _find_rate(rates, "realtime", realtime_provider, realtime_model)
        if rate is not None and rate.get("input_usd_per_1m") is None:
            cost["realtime"] += minutes * _num(rate.get("usd_per_minute"))
        elif rate is not None:
            # Priced per token, but the call reported none.
            unrecorded = True
        else:
            miss("realtime", realtime_provider, realtime_model)

    for model, characters in _entries(usage, "tts"):
        provider = config.get("tts_provider")
        rate = _find_rate(rates, "tts", provider, model)
        if rate is None:
            miss("tts", provider, model)
        elif rate.get("usd_per_1m_chars") is not None:
            cost["tts"] += _num(characters) * _num(rate["usd_per_1m_chars"]) / 1_000_000
        else:
            cost["tts"] += minutes * _num(rate.get("usd_per_minute"))

    stt_model = config.get("stt_model")
    if stt_model and seconds > 0:
        # Streaming transcription is billed for the whole time the call is open.
        provider = config.get("stt_provider")
        rate = _find_rate(rates, "stt", provider, stt_model)
        if rate is None:
            miss("stt", provider, stt_model)
        else:
            cost["stt"] += minutes * _num(rate.get("usd_per_minute"))

    mode = str(run.get("mode") or "")
    if mode not in _NOT_CARRIER_MODES and seconds > 0:
        inbound = run.get("call_type") == "inbound"
        number = run.get("caller_number" if inbound else "phone_number")
        if inbound:
            # An inbound call is priced by the number that was dialled: ours.
            number = run.get("called_number") or number
        else:
            number = number or run.get("called_number")
        for route in _telephony_routes(inbound, number):
            rate = _find_rate(rates, "telephony", mode, route)
            if rate is not None:
                # Carriers bill every started minute.
                cost["telephony"] += math.ceil(minutes) * _num(rate.get("usd_per_minute"))
                break
        else:
            miss("telephony", mode, "inbound" if inbound else "outbound")

    return dict(cost), unpriced, unrecorded


# ---------------------------------------------------------------------- summary
def month_start(now: datetime, months_back: int) -> datetime:
    """First instant (UTC) of the month ``months_back`` before ``now``'s."""
    index = now.year * 12 + now.month - 1 - months_back
    return datetime(index // 12, index % 12 + 1, 1, tzinfo=UTC)


def _month_key(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m")


def _margin(revenue: float, cost: float) -> float | None:
    return round((revenue - cost) / revenue * 100, 1) if revenue > 0 else None


def _change(current: float, previous: float) -> float | None:
    if previous <= 0:
        return None
    return round((current - previous) / previous * 100, 1)


def _money(value: float) -> float:
    return round(value, 2)


FX_KEY = "billing.fx_rates"


async def load_fx_rates() -> dict[str, float]:
    """Fixed USD-per-unit rates set by the super admin (no live FX). USD is 1."""
    stored = await db_client.get_billing_setting(FX_KEY) or {}
    rates = {
        str(k).upper(): float(v)
        for k, v in stored.items()
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
    }
    rates["USD"] = 1.0
    return rates


async def finance_summary(months: int, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    start = month_start(now, months - 1)
    previous_start = month_start(now, months * 2 - 1)

    rates = await db_client.list_provider_rates()
    monthly = {
        _month_key(month_start(now, back)): {"revenue": 0.0, "cost": 0.0}
        for back in range(months - 1, -1, -1)
    }
    organizations: dict[int, dict[str, float]] = defaultdict(
        lambda: {"revenue": 0.0, "cost": 0.0, "minutes": 0.0}
    )
    by_plan: dict[str, dict[str, float]] = defaultdict(
        lambda: {"revenue": 0.0, "sales": 0}
    )
    by_service: dict[str, float] = defaultdict(float)
    unpriced: Counter[str] = Counter()
    unrecorded_runs = 0
    previous = {"revenue": 0.0, "cost": 0.0}

    fx = await load_fx_rates()
    native: dict[str, dict[str, float]] = defaultdict(lambda: {"revenue": 0.0, "usd": 0.0, "sales": 0})
    unconverted: set[str] = set()

    for sale in await db_client.finance_sales(previous_start):
        currency = (sale.get("currency") or "USD").upper()
        major = sale["amount_cents"] / 100
        rate = fx.get(currency)
        if rate is None:
            unconverted.add(currency)
        amount = major * (rate or 0.0)  # no rate: kept out of the USD total, never guessed
        if sale["paid_at"] < start:
            previous["revenue"] += amount
            continue
        bucket = monthly.get(_month_key(sale["paid_at"]))
        if bucket is None:
            continue
        row = native[currency]
        row["revenue"] += major
        row["usd"] += amount
        row["sales"] += 1
        bucket["revenue"] += amount
        organizations[sale["organization_id"]]["revenue"] += amount
        by_plan[sale["plan_name"]]["revenue"] += amount
        by_plan[sale["plan_name"]]["sales"] += 1

    async for run in db_client.finance_runs(previous_start):
        cost, missing, unrecorded = run_cost(run, rates)
        total = sum(cost.values())
        if run["created_at"] < start:
            previous["cost"] += total
            continue
        bucket = monthly.get(_month_key(run["created_at"]))
        if bucket is None:
            continue
        bucket["cost"] += total
        row = organizations[run["organization_id"]]
        row["cost"] += total
        row["minutes"] += _num((run["usage_info"] or {}).get("call_duration_seconds")) / 60
        for service, value in cost.items():
            by_service[service] += value
        unpriced.update(missing)
        unrecorded_runs += unrecorded

    revenue = sum(m["revenue"] for m in monthly.values())
    cost = sum(m["cost"] for m in monthly.values())
    minutes = await db_client.finance_minutes(start)
    names = await db_client.finance_organization_names(list(organizations))
    recent = await db_client.finance_recent_purchases(limit=20)
    recent_names = await db_client.finance_organization_names(
        [p["organization_id"] for p in recent]
    )

    return {
        "months": months,
        "totals": {
            "revenue": _money(revenue),
            "cost": _money(cost),
            "profit": _money(revenue - cost),
            "margin_percent": _margin(revenue, cost),
            "revenue_change_percent": _change(revenue, previous["revenue"]),
            "cost_change_percent": _change(cost, previous["cost"]),
            "sales": int(sum(p["sales"] for p in by_plan.values())),
        },
        # Revenue above is USD-normalised with the fixed `billing.fx_rates`
        # table; this is what was actually charged, per currency.
        "revenue_by_currency": [
            {
                "currency": cur,
                "revenue": _money(v["revenue"]),
                "revenue_usd": _money(v["usd"]),
                "sales": int(v["sales"]),
                "rate_to_usd": fx.get(cur),
            }
            for cur, v in sorted(native.items(), key=lambda i: -i[1]["usd"])
        ],
        "unconverted_currencies": sorted(unconverted),
        "minutes": {key: round(value, 1) for key, value in minutes.items()},
        "monthly": [
            {
                "month": key,
                "revenue": _money(value["revenue"]),
                "cost": _money(value["cost"]),
                "profit": _money(value["revenue"] - value["cost"]),
                "margin_percent": _margin(value["revenue"], value["cost"]),
            }
            for key, value in monthly.items()
        ],
        "cost_by_service": [
            {"service": service, "cost": round(by_service[service], 4)}
            for service in COST_SERVICES
            if by_service.get(service, 0) > 0
        ],
        "by_plan": [
            {"plan": name, "revenue": _money(v["revenue"]), "sales": int(v["sales"])}
            for name, v in sorted(by_plan.items(), key=lambda i: -i[1]["revenue"])
        ],
        "organizations": [
            {
                "organization_id": org_id,
                "name": names.get(org_id, f"Organization {org_id}"),
                "revenue": _money(v["revenue"]),
                "cost": _money(v["cost"]),
                "profit": _money(v["revenue"] - v["cost"]),
                "margin_percent": _margin(v["revenue"], v["cost"]),
                "minutes_used": round(v["minutes"], 1),
            }
            for org_id, v in sorted(
                organizations.items(), key=lambda i: (-i[1]["revenue"], -i[1]["cost"])
            )
        ],
        "recent_purchases": [
            {
                **p,
                "organization_name": recent_names.get(
                    p["organization_id"], f"Organization {p['organization_id']}"
                ),
            }
            for p in recent
        ],
        "unrecorded_runs": unrecorded_runs,
        "unpriced": [
            {"item": item, "runs": runs} for item, runs in unpriced.most_common()
        ],
    }
