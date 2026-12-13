"""Connects bought minutes to calls: no plan or no minutes means no new call,
and a finished call takes its minutes off.

Only super admins are not limited. Everyone else needs unused plan minutes
before any call or test can start.
"""

from typing import Any

from loguru import logger

from api.db import db_client
from api.enums import WorkflowRunMode
from api.services.billing.flags import ledger_reads_enabled

PLAN_MINUTES_EXHAUSTED_MESSAGE = (
    "You have used all the minutes in your plan, or your plan has expired. "
    "Please buy a plan from the Plans page to keep calling."
)
PLAN_REQUIRED_MESSAGE = (
    "You need a plan before you can make calls. "
    "Please buy one from the Plans page."
)


TRIAL_EXPIRED_MESSAGE = (
    "Your free trial has ended. Please choose a plan from the Billing page to keep calling."
)
LEDGER_REFUSAL_MESSAGES = {
    "plan_required": PLAN_REQUIRED_MESSAGE,
    "trial_expired": TRIAL_EXPIRED_MESSAGE,
    "minutes_exhausted": PLAN_MINUTES_EXHAUSTED_MESSAGE,
    "run_already_settled": "This call has already finished and cannot be started again.",
}
DEFAULT_HOLD_MINUTES = 5.0


async def get_wallet(organization_id: int) -> dict[str, Any]:
    """Wallet in the shape `db_client.get_wallet` returns: from the ledger when
    the `ledger_reads` flag is on, else the old plan tables."""
    if not await ledger_reads_enabled():
        return await db_client.get_wallet(organization_id)
    state = await db_client.get_billing_state(organization_id)
    return {
        "has_purchased": bool(state["has_paid"]),
        "minutes_remaining": float(state["minutes_remaining"]),
        "next_expiry": state["next_expiry"],
        "active_purchases": [],  # per-purchase rows do not exist in the ledger
    }


def is_unlimited_user(user: Any) -> bool:
    return getattr(user, "is_superuser", False) is True


def call_is_unlimited(*, actor: Any, agent_owner: Any) -> bool:
    """Whether this call needs no plan.

    The person starting the call decides. Calls nobody starts by hand (inbound,
    campaign, public API) go by who owns the agent.
    """
    return is_unlimited_user(actor if actor is not None else agent_owner)


async def plan_minutes_block_reason(
    organization_id: int, *, unlimited: bool = False
) -> str | None:
    """Why this organization may not start a call, or None when it may.

    Fails open: if the plans tables cannot be read, calls are not blocked.
    """
    if unlimited:
        return None
    try:
        wallet = await db_client.get_wallet(organization_id)
    except Exception as exc:  # noqa: BLE001 - never block calls on a plans outage
        logger.error("Plan wallet lookup failed for org {}: {}", organization_id, exc)
        return None
    if wallet["minutes_remaining"] > 0:
        return None
    if wallet["has_purchased"]:
        return PLAN_MINUTES_EXHAUSTED_MESSAGE
    return PLAN_REQUIRED_MESSAGE


def hold_minutes_for(workflow_configurations: Any) -> float:
    """Reservation size: the workflow's max call duration (seconds) in minutes."""
    seconds = (workflow_configurations or {}).get("max_call_duration")
    return seconds / 60.0 if isinstance(seconds, (int, float)) and seconds > 0 else DEFAULT_HOLD_MINUTES


async def ledger_start_block(
    organization_id: int,
    *,
    workflow_run_id: int | None,
    hold_minutes: float = DEFAULT_HOLD_MINUTES,
    unlimited: bool = False,
) -> tuple[str, str] | None:
    """Ledger gate (billing-design 2.4): reserve minutes for the run.

    Returns (code, message) when the run is refused, None when allowed. Fails
    closed: a ledger read/write error refuses with `quota_check_failed`.
    """
    if unlimited:
        return None
    try:
        res = await db_client.reserve_minutes(
            organization_id, workflow_run_id, hold_minutes
        )
    except Exception as exc:  # noqa: BLE001 - fail closed, never open
        logger.error("Ledger reserve failed for org {}: {}", organization_id, exc)
        return "quota_check_failed", "Could not verify your minutes. Please try again."
    if res["ok"]:
        return None
    code = res["reason"]
    return code, LEDGER_REFUSAL_MESSAGES.get(code, PLAN_MINUTES_EXHAUSTED_MESSAGE)


async def release_run_reservation(organization_id: int, workflow_run_id: int) -> None:
    """Best-effort release (ledger flag on only); an unreleased hold expires on
    its own (hold + 10 min)."""
    try:
        if not await ledger_reads_enabled():
            return
        await db_client.release_reservation(organization_id, workflow_run_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("Reservation release failed for run {}: {}", workflow_run_id, exc)


def _blocked_channel(run: Any) -> str:
    mode = str(getattr(run, "mode", "") or "")
    if mode == WorkflowRunMode.TEXTCHAT.value:
        return "chat"
    if "webrtc" in mode.lower():
        return "web"
    if getattr(run, "campaign_id", None):
        return "campaign"
    call_type = getattr(run, "call_type", None)
    value = getattr(call_type, "value", call_type)
    return "inbound" if value == "inbound" else "outbound"


async def record_blocked_call(
    *, organization_id: int, workflow: Any, workflow_run_id: int | None, reason: str
) -> None:
    """Keep a refused call so the people concerned get a notification."""
    if workflow_run_id is None:
        # Nothing was placed (e.g. pressing "start campaign"); the screen that
        # asked already shows the message.
        return
    try:
        run = await db_client.get_workflow_run_by_id(workflow_run_id)
        if run is None:
            return
        channel = _blocked_channel(run)
        context = getattr(run, "initial_context", None) or {}
        key = "caller_number" if channel == "inbound" else "phone_number"
        phone = context.get(key) or context.get("called_number")
        await db_client.record_blocked_call(
            organization_id=organization_id,
            agent_owner_id=getattr(workflow, "user_id", None),
            workflow_id=getattr(workflow, "id", None),
            workflow_name=getattr(workflow, "name", None),
            channel=channel,
            phone_number=str(phone)[:64] if phone else None,
            reason=reason,
        )
    except Exception as exc:  # noqa: BLE001 - a notification must not change the answer
        logger.error("Could not record blocked call {}: {}", workflow_run_id, exc)


async def deduct_completed_run(workflow_run_id: int) -> None:
    """Take a finished call's minutes from the organization's plans.

    With the ledger flag on, a failure is raised so the caller can retry: the
    settle is idempotent per run and swallowing it would lose revenue.
    """
    ledger_on = await ledger_reads_enabled()
    try:
        run = await db_client.get_workflow_run_by_id(workflow_run_id)
        organization_id = getattr(getattr(run, "workflow", None), "organization_id", None)
        # Text chats are charged like calls: their elapsed session time is
        # recorded in usage_info["call_duration_seconds"] on completion.
        if run is None:
            if ledger_on and organization_id is not None:
                await db_client.release_reservation(organization_id, workflow_run_id)
            return
        if organization_id is None:
            return
        # A super admin's own agents never spend plan minutes, even when clients
        # of the same organization have bought some.
        if is_unlimited_user(getattr(run.workflow, "user", None)):
            if ledger_on:
                await db_client.release_reservation(organization_id, workflow_run_id)
            return
        usage = getattr(run, "usage_info", None) or {}
        seconds = float(usage.get("call_duration_seconds") or 0)
        if ledger_on:
            # Zero seconds releases the hold; idempotent per run.
            res = await db_client.settle_usage(
                organization_id, workflow_run_id, round(seconds / 60.0, 3)
            )
            logger.info("Ledger settle for run {}: {}", workflow_run_id, res)
            from api.tasks.billing_topup import enqueue_auto_topup  # lazy: avoids an import cycle

            await enqueue_auto_topup(organization_id)  # after the settle committed
            return
        wallet = await db_client.get_wallet(organization_id)
        if not wallet["has_purchased"]:
            return
        if seconds <= 0:
            return
        taken = await db_client.deduct_usage(
            organization_id, workflow_run_id, seconds / 60.0
        )
        logger.info(
            "Plan minutes used by run {}: {:.2f} min (org {})",
            workflow_run_id,
            taken,
            organization_id,
        )
    except Exception as exc:  # noqa: BLE001 - old path must not break call wrap-up
        if ledger_on:
            raise
        logger.error("Plan minutes deduction failed for run {}: {}", workflow_run_id, exc)
