"""What one minute of a call costs us, and what we charge for it.

All money is USD. Rates come from the provider rate card (``provider_rates``);
the usage assumptions turn token / character prices into a per-minute figure.
Nothing here touches the database, so it is easy to test and to reuse from the
live calculator in the super admin screen.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

SERVICE_TYPES = ("llm", "stt", "tts", "realtime", "telephony")

# Usage assumptions for one minute of conversation. They are estimates meant to
# be calibrated against real provider invoices, and the super admin can change
# every one of them.
DEFAULT_ASSUMPTIONS: dict[str, float] = {
    # The prompt and history are re-sent on every turn, so input dominates.
    "llm_input_tokens_per_min": 10000,
    "llm_output_tokens_per_min": 200,
    # The agent talks roughly half of the minute.
    "tts_chars_per_min": 500,
    # Speech-to-speech: user audio streams in; the agent speaks about half.
    "realtime_audio_in_tokens_per_min": 600,
    "realtime_audio_out_tokens_per_min": 600,
    # Re-billed conversation context in speech-to-speech sessions.
    "realtime_context_overhead_pct": 50,
    # Our profit on top of cost (price = cost x 1.30).
    "markup_percent": 30,
}

MIN_CHARGE_CENTS = 50  # Stripe's minimum charge in USD


class MissingRate(ValueError):
    """A selected model has no price in the rate card."""


@dataclass
class Component:
    service_type: str
    label: str
    cost_per_minute: float
    detail: str = ""


@dataclass
class Estimate:
    components: list[Component] = field(default_factory=list)
    cost_per_minute: float = 0.0
    markup_percent: float = 0.0
    price_per_minute: float = 0.0
    profit_per_minute: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "components": [c.__dict__ for c in self.components],
            "cost_per_minute": self.cost_per_minute,
            "markup_percent": self.markup_percent,
            "price_per_minute": self.price_per_minute,
            "profit_per_minute": self.profit_per_minute,
        }


def merge_assumptions(overrides: Mapping[str, Any] | None) -> dict[str, float]:
    merged = dict(DEFAULT_ASSUMPTIONS)
    for key, value in (overrides or {}).items():
        if key in merged and value is not None:
            merged[key] = float(value)
    return merged


def _num(value: Any) -> float:
    return float(value) if value is not None else 0.0


def llm_cost_per_minute(rate: Mapping[str, Any], a: Mapping[str, float]) -> float:
    return (
        a["llm_input_tokens_per_min"] * _num(rate.get("input_usd_per_1m"))
        + a["llm_output_tokens_per_min"] * _num(rate.get("output_usd_per_1m"))
    ) / 1_000_000


def stt_cost_per_minute(rate: Mapping[str, Any]) -> float:
    return _num(rate.get("usd_per_minute"))


def tts_cost_per_minute(rate: Mapping[str, Any], a: Mapping[str, float]) -> float:
    if rate.get("usd_per_1m_chars") is not None:
        return a["tts_chars_per_min"] * _num(rate["usd_per_1m_chars"]) / 1_000_000
    return _num(rate.get("usd_per_minute"))


def realtime_cost_per_minute(rate: Mapping[str, Any], a: Mapping[str, float]) -> float:
    # Some realtime products bill a flat per-minute rate (e.g. gpt-live-1).
    if rate.get("usd_per_minute") is not None and rate.get("input_usd_per_1m") is None:
        return _num(rate["usd_per_minute"])
    audio = (
        a["realtime_audio_in_tokens_per_min"] * _num(rate.get("input_usd_per_1m"))
        + a["realtime_audio_out_tokens_per_min"] * _num(rate.get("output_usd_per_1m"))
    ) / 1_000_000
    return audio * (1 + a["realtime_context_overhead_pct"] / 100)


def telephony_cost_per_minute(rate: Mapping[str, Any]) -> float:
    return _num(rate.get("usd_per_minute"))


def _find(
    rates: Iterable[Mapping[str, Any]], service_type: str, provider: str, model: str
) -> Mapping[str, Any]:
    for r in rates:
        if (
            r["service_type"] == service_type
            and r["provider"] == provider
            and r["model"] == model
        ):
            return r
    raise MissingRate(f"No rate for {service_type} {provider}/{model}")


def estimate_cost(
    selection: Mapping[str, Any],
    rates: Iterable[Mapping[str, Any]],
    assumptions: Mapping[str, Any] | None = None,
) -> Estimate:
    """Cost and price per minute for a chosen voice stack.

    ``selection`` is one of:
      * ``{"mode": "realtime", "realtime": {provider, model}, "telephony": {...}|None}``
      * ``{"mode": "cascade", "llm": {...}, "stt": {...}, "tts": {...}, "telephony": {...}|None}``
    Each entry is ``{"provider": str, "model": str}``. ``telephony`` is optional
    (web calls carry no carrier cost).
    """
    rates = list(rates)
    a = merge_assumptions(assumptions)
    est = Estimate(markup_percent=a["markup_percent"])

    def add(service_type: str, key: str, fn) -> None:
        sel = selection.get(key)
        if not sel:
            raise MissingRate(f"Pick a {service_type} model")
        rate = _find(rates, service_type, sel["provider"], sel["model"])
        est.components.append(
            Component(
                service_type=service_type,
                label=f"{sel['provider']} / {sel['model']}",
                cost_per_minute=fn(rate),
                detail=str(rate.get("notes") or ""),
            )
        )

    mode = selection.get("mode", "cascade")
    if mode == "realtime":
        add("realtime", "realtime", lambda r: realtime_cost_per_minute(r, a))
    else:
        add("llm", "llm", lambda r: llm_cost_per_minute(r, a))
        add("stt", "stt", stt_cost_per_minute)
        add("tts", "tts", lambda r: tts_cost_per_minute(r, a))

    if selection.get("telephony"):
        add("telephony", "telephony", telephony_cost_per_minute)

    est.cost_per_minute = sum(c.cost_per_minute for c in est.components)
    est.price_per_minute = est.cost_per_minute * (1 + est.markup_percent / 100)
    est.profit_per_minute = est.price_per_minute - est.cost_per_minute
    return est


def price_cents(minutes: float, price_per_minute: float) -> int:
    """Plan price in whole cents, rounded up so the margin is never undercut."""
    cents = math.ceil(round(minutes * price_per_minute * 100, 6))
    return max(cents, MIN_CHARGE_CENTS)


def margin_percent(
    price_usd: float, minutes: float, cost_per_minute: float
) -> float | None:
    """Profit over cost for a plan: (price - cost) / cost x 100."""
    total_cost = minutes * cost_per_minute
    if total_cost <= 0:
        return None
    return (price_usd - total_cost) / total_cost * 100
