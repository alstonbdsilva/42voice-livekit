"""Maintenance mode and per-feature switches.

Stored in ``platform_configurations`` under ``platform.maintenance`` (the same
mechanism as the billing flags) and read through a short in-process cache, so
a change reaches every worker within TTL_SECONDS.

``MaintenanceMiddleware`` enforces it for the whole API: while the platform (or
the feature a request belongs to) is switched off, everybody except a signed-in
developer gets a 503. Only developers can change the switches
(``/developer/maintenance``).
"""

import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import parse_qs

from loguru import logger

# Same value as API_PREFIX in api/app.py (importing it from there is circular).
API_PREFIX = "/api/v1"
KEY = "platform.maintenance"
TTL_SECONDS = 5
RETRY_AFTER_SECONDS = 300
DEFAULT_MESSAGE = "We are doing some maintenance. Please try again in a little while."
DEFAULT_FEATURE_MESSAGE = "This feature is temporarily unavailable."


@dataclass(frozen=True)
class Feature:
    label: str
    description: str
    prefixes: tuple[str, ...]  # under API_PREFIX


# Each feature is a set of route prefixes, so switching one off needs no code
# in the routes themselves.
FEATURES: dict[str, Feature] = {
    "campaigns": Feature(
        "Campaigns",
        "Campaign API: creating, editing, starting and pausing campaigns.",
        ("/campaign",),
    ),
    "telephony": Feature(
        "Telephony",
        "Phone calls: outbound call requests and inbound provider webhooks.",
        ("/telephony",),
    ),
    "web_calls": Feature(
        "Web calls",
        "Browser (WebRTC) calls and call testing.",
        ("/ws",),
    ),
    "knowledge_base": Feature(
        "Knowledge base",
        "Uploading and searching knowledge base documents.",
        ("/knowledge-base",),
    ),
    "billing": Feature(
        "Billing",
        "Plans, checkout and top-ups. Payment provider webhooks stay on.",
        ("/billing",),
    ),
    "public_embed": Feature(
        "Website widget",
        "The embeddable widget and its chat on customer websites.",
        ("/public/embed",),
    ),
}

# Never blocked: health checks, the status the UI polls, sign-in (a developer
# has to be able to get in, and the UI has to learn who the user is), the
# developer console (it has its own developer-only check), and payment provider
# webhooks (money events must not be dropped).
EXEMPT_PREFIXES = (
    "/health",
    "/platform/status",
    "/auth",
    "/developer",
    "/billing/webhooks",
)

_cache: tuple[float, dict] | None = None


def invalidate_cache() -> None:
    global _cache
    _cache = None


def normalize(stored: dict | None) -> dict:
    """Stored value -> full state with every known feature present."""
    stored = stored or {}
    stored_features = stored.get("features") or {}
    features = {}
    for key in FEATURES:
        f = stored_features.get(key) or {}
        features[key] = {
            "disabled": bool(f.get("disabled", False)),
            "message": (f.get("message") or None),
        }
    return {
        "enabled": bool(stored.get("enabled", False)),
        "message": stored.get("message") or None,
        "features": features,
        "updated_at": stored.get("updated_at"),
        "updated_by_user_id": stored.get("updated_by_user_id"),
    }


async def get_state() -> dict:
    global _cache
    now = time.monotonic()
    if _cache and now - _cache[0] < TTL_SECONDS:
        return _cache[1]
    from api.db import db_client

    try:
        stored = await db_client.get_maintenance_config(KEY)
    except Exception:
        # Keep serving the last known state; with none, the platform stays open
        # (a database outage must not look like planned maintenance).
        logger.exception("maintenance state read failed")
        return _cache[1] if _cache else normalize(None)
    state = normalize(stored)
    _cache = (now, state)
    return state


async def set_state(
    *,
    enabled: bool,
    message: str | None,
    features: dict[str, dict],
    actor_user_id: int,
    reason: str | None = None,
    **audit,
) -> dict:
    from api.db import db_client

    current = await db_client.get_maintenance_config(KEY)
    value = normalize(current)
    value["enabled"] = bool(enabled)
    value["message"] = (message or "").strip() or None
    for key, f in features.items():
        if key not in FEATURES:
            raise ValueError(f"Unknown feature: {key}")
        value["features"][key] = {
            "disabled": bool(f.get("disabled", False)),
            "message": (f.get("message") or "").strip() or None,
        }
    value["updated_at"] = datetime.now(UTC).isoformat()
    value["updated_by_user_id"] = actor_user_id
    await db_client.set_maintenance_config(
        KEY, value, actor_user_id=actor_user_id, reason=reason, **audit
    )
    invalidate_cache()
    return normalize(value)


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def blocked(path: str, state: dict) -> dict | None:
    """The 503 body for this request path, or None if it may proceed."""
    if not _under(path, API_PREFIX):
        return None
    rel = path[len(API_PREFIX) :] or "/"
    if any(_under(rel, p) for p in EXEMPT_PREFIXES):
        return None
    if state["enabled"]:
        return {
            "detail": state["message"] or DEFAULT_MESSAGE,
            "code": "maintenance",
            "feature": None,
        }
    for key, feature in FEATURES.items():
        f = state["features"][key]
        if f["disabled"] and any(_under(rel, p) for p in feature.prefixes):
            return {
                "detail": f["message"] or DEFAULT_FEATURE_MESSAGE,
                "code": "feature_disabled",
                "feature": key,
            }
    return None


def public_status(state: dict) -> dict:
    return {
        "maintenance": state["enabled"],
        "message": (state["message"] or DEFAULT_MESSAGE) if state["enabled"] else None,
        "disabled_features": [
            {
                "key": key,
                "label": FEATURES[key].label,
                "message": f["message"] or DEFAULT_FEATURE_MESSAGE,
            }
            for key, f in state["features"].items()
            if f["disabled"]
        ],
    }


async def _is_developer(scope) -> bool:
    """Bearer session of a developer. API keys never bypass maintenance."""
    authorization = None
    for name, value in scope.get("headers") or []:
        if name == b"authorization":
            authorization = value.decode("latin-1")
            break
    if not authorization and scope["type"] == "websocket":
        token = parse_qs(scope.get("query_string", b"").decode("latin-1")).get("token")
        if token:
            authorization = f"Bearer {token[0]}"
    if not authorization:
        return False
    from api.services.auth.depends import _authenticate

    try:
        user = await _authenticate(authorization, None)
    except Exception:
        return False
    return bool(getattr(user, "is_developer", False))


class MaintenanceMiddleware:
    """Pure ASGI so it also covers WebSockets and the mounted MCP app."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or scope.get("method") == "OPTIONS":
            return await self.app(scope, receive, send)

        body = blocked(scope.get("path", ""), await get_state())
        if body is None or await _is_developer(scope):
            return await self.app(scope, receive, send)

        if scope["type"] == "websocket":
            # 1013 = "try again later"; sent before accept, so the handshake fails.
            await send({"type": "websocket.close", "code": 1013, "reason": body["code"]})
            return
        payload = json.dumps(body).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 503,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(payload)).encode()),
                    (b"retry-after", str(RETRY_AFTER_SECONDS).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": payload})
