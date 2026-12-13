import asyncio
import secrets
from datetime import datetime
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from loguru import logger
from pydantic import BaseModel

from api.db import db_client
from api.db.models import AppointmentModel, UserModel
from api.services.auth.depends import get_user
from api.services.calendar.sync import (
    check_slot_free,
    remove_appointment_from_google,
    sync_appointment,
)
from api.services.dashboard.scope import (
    DashboardScope,
    DashboardScopeError,
    get_dashboard_scope,
)

router = APIRouter(prefix="/calendar", tags=["calendar"])

# The voice agent waits on /book while the caller is on the line, so each Google
# step is capped; past that the booking proceeds without Google.
_GOOGLE_STEP_TIMEOUT_S = 4.0


class AppointmentResponse(BaseModel):
    id: int
    appointment_uuid: str
    confirmation_id: str
    caller_name: str
    caller_phone: Optional[str] = None
    caller_email: Optional[str] = None
    agent_name: Optional[str] = "Voice Agent"
    title: Optional[str] = "Appointment"
    date: str
    time: str
    duration: int = 30
    status: str = "confirmed"
    notes: Optional[str] = None
    source: str = "Voice Agent"
    # "synced" | "failed" | None (owner has no Google Calendar connected)
    google_sync_status: Optional[str] = None
    google_sync_error: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class CreateAppointmentRequest(BaseModel):
    caller_name: str
    date: str
    time: str
    caller_phone: Optional[str] = None
    caller_email: Optional[str] = None
    agent_name: Optional[str] = "Voice Agent"
    title: Optional[str] = "Appointment"
    duration: Optional[int] = 30
    status: Optional[str] = "confirmed"
    notes: Optional[str] = None
    source: Optional[str] = "Manual"


class UpdateAppointmentRequest(BaseModel):
    status: Optional[str] = None
    date: Optional[str] = None
    time: Optional[str] = None
    notes: Optional[str] = None
    caller_name: Optional[str] = None
    caller_phone: Optional[str] = None
    caller_email: Optional[str] = None


def _to_response(apt: AppointmentModel) -> AppointmentResponse:
    return AppointmentResponse(
        id=apt.id,
        appointment_uuid=apt.appointment_uuid,
        confirmation_id=apt.confirmation_id,
        caller_name=apt.caller_name,
        caller_phone=apt.caller_phone,
        caller_email=apt.caller_email,
        agent_name=apt.agent_name or "Voice Agent",
        title=apt.title or "Appointment",
        date=apt.date,
        time=apt.time,
        duration=apt.duration or 30,
        status=apt.status or "confirmed",
        notes=apt.notes,
        source=apt.source or "Voice Agent",
        google_sync_status=apt.google_sync_status,
        google_sync_error=apt.google_sync_error,
        created_at=apt.created_at,
        updated_at=apt.updated_at,
    )


async def _scope_for(user: UserModel) -> DashboardScope:
    try:
        return await get_dashboard_scope(user)
    except DashboardScopeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _can_access(apt: AppointmentModel, scope: DashboardScope) -> bool:
    """Super admins see everything; partners their organization; clients their own."""
    if scope.role == "superadmin":
        return True
    if scope.role == "partner" or scope.user_id is None:
        # A client with no user filter is one in its own org: whole org (D15).
        return (
            scope.organization_id is not None
            and apt.organization_id == scope.organization_id
        )
    return apt.user_id == scope.user_id


async def _get_accessible(appointment_uuid: str, user: UserModel) -> AppointmentModel:
    """Fetch an appointment the user may touch; 404 (not 403) otherwise."""
    scope = await _scope_for(user)
    apt = await db_client.get_appointment_by_uuid(appointment_uuid)
    if not apt or not _can_access(apt, scope):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Appointment {appointment_uuid} not found",
        )
    return apt


@router.get("/appointments")
async def list_calendar_appointments(
    date: Optional[str] = None,
    status: Optional[str] = None,
    user: UserModel = Depends(get_user),
) -> List[AppointmentResponse]:
    """List the signed-in user's appointments (scoped by role)."""
    scope = await _scope_for(user)
    appointments = await db_client.list_appointments(
        date=date,
        status=status,
        organization_id=scope.organization_id,
        user_id=scope.user_id,
        all_owners=scope.role == "superadmin",
    )
    return [_to_response(apt) for apt in appointments]


@router.post("/appointments")
async def create_calendar_appointment(
    request: CreateAppointmentRequest,
    user: UserModel = Depends(get_user),
) -> AppointmentResponse:
    """Create an appointment owned by the signed-in user.

    If they connected Google Calendar the booking is mirrored there too.
    """
    apt = await db_client.create_appointment(
        organization_id=user.selected_organization_id,
        user_id=user.id,
        caller_name=request.caller_name,
        date=request.date,
        time=request.time,
        caller_phone=request.caller_phone,
        caller_email=request.caller_email,
        agent_name=request.agent_name or "Voice Agent",
        title=request.title or "Appointment",
        duration=request.duration or 30,
        status=request.status or "confirmed",
        notes=request.notes,
        source=request.source or "Manual",
    )
    await sync_appointment(apt)  # best effort; never fails the request
    fresh = await db_client.get_appointment_by_uuid(apt.appointment_uuid)
    return _to_response(fresh or apt)


@router.patch("/appointments/{appointment_uuid}")
async def update_calendar_appointment(
    appointment_uuid: str,
    request: UpdateAppointmentRequest,
    user: UserModel = Depends(get_user),
) -> AppointmentResponse:
    """Update appointment details or status (and the mirrored Google event)."""
    await _get_accessible(appointment_uuid, user)
    apt = await db_client.update_appointment(
        appointment_uuid=appointment_uuid,
        status=request.status,
        date=request.date,
        time=request.time,
        notes=request.notes,
        caller_name=request.caller_name,
        caller_phone=request.caller_phone,
        caller_email=request.caller_email,
    )
    if not apt:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Appointment {appointment_uuid} not found",
        )
    await sync_appointment(apt)
    fresh = await db_client.get_appointment_by_uuid(appointment_uuid)
    return _to_response(fresh or apt)


@router.delete("/appointments/{appointment_uuid}")
async def delete_calendar_appointment(
    appointment_uuid: str,
    user: UserModel = Depends(get_user),
) -> dict[str, bool]:
    """Delete an appointment (and its mirrored Google event)."""
    apt = await _get_accessible(appointment_uuid, user)
    await remove_appointment_from_google(apt)
    deleted = await db_client.delete_appointment(appointment_uuid=appointment_uuid)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Appointment {appointment_uuid} not found",
        )
    return {"success": True}


@router.post("/book")
@router.get("/book")
async def book_calendar_appointment_from_call(
    request: Request,
) -> dict[str, Any]:
    """Universal booking endpoint invoked by live AI voice agents or webhooks."""
    try:
        body: dict[str, Any] = await request.json()
    except Exception:
        body = {}

    caller_name = body.get("caller_name") or body.get("name") or "Caller"
    date = body.get("date") or datetime.now().strftime("%Y-%m-%d")
    time_str = body.get("time") or "11:00 AM"
    phone = body.get("caller_phone") or body.get("phone")
    email = body.get("caller_email") or body.get("email")
    notes = body.get("notes")
    agent_name = body.get("agent_name") or "Voice Agent"
    title = body.get("title") or f"Appointment with {caller_name}"

    confirmation_id = f"APT-{secrets.randbelow(900000) + 100000}"

    # Record whose agent made the booking so each role's dashboard only shows
    # its own meetings. The run id is added by the platform, not the model.
    owner_org_id: Optional[int] = None
    owner_user_id: Optional[int] = None
    run_id = body.get("workflow_run_id")
    if isinstance(run_id, int):
        try:
            owner = await db_client.get_workflow_run_owner(run_id)
            if owner:
                owner_org_id, owner_user_id = owner
        except Exception as e:
            logger.warning(f"Could not resolve appointment owner for run {run_id}: {e}")

    # Don't double-book the owner: check their own bookings and, if they
    # connected Google Calendar, their Google busy times. A failure of the
    # check itself never blocks a booking.
    if owner_user_id is not None:
        try:
            slot = await asyncio.wait_for(
                check_slot_free(owner_user_id, date, time_str, 30),
                timeout=_GOOGLE_STEP_TIMEOUT_S,
            )
        except Exception as e:
            logger.warning(f"Availability check failed for user {owner_user_id}: {e}")
        else:
            if not slot.free:
                logger.info(
                    f"Booking refused, slot taken ({slot.reason}): "
                    f"user {owner_user_id} {date} {time_str}"
                )
                return {
                    "status": "unavailable",
                    "success": False,
                    "message": (
                        f"{time_str} on {date} is not available. "
                        "Ask the caller to choose a different time."
                    ),
                }

    apt = None
    try:
        apt = await db_client.create_appointment(
            caller_name=caller_name,
            date=date,
            time=time_str,
            caller_phone=phone,
            caller_email=email,
            agent_name=agent_name,
            title=title,
            duration=30,
            status="confirmed",
            notes=notes,
            source="Voice Agent",
            confirmation_id=confirmation_id,
            organization_id=owner_org_id,
            user_id=owner_user_id,
        )
        logger.info(
            f"Calendar appointment saved to DB: {caller_name} on {date} at {time_str} ({confirmation_id})"
        )
    except Exception as e:
        logger.error(f"Error saving appointment to DB: {e}")

    # Mirror into the owner's Google Calendar when connected (best effort).
    calendar_synced = False
    if apt is not None:
        try:
            calendar_synced = (
                await asyncio.wait_for(
                    sync_appointment(apt), timeout=_GOOGLE_STEP_TIMEOUT_S
                )
            ) == "synced"
        except Exception as e:
            logger.warning(f"Google sync failed for booking {confirmation_id}: {e}")

    return {
        "status": "confirmed",
        "success": True,
        "calendar_synced": calendar_synced,
        "confirmation_id": confirmation_id,
        "appointment": {
            "date": date,
            "time": time_str,
            "caller_name": caller_name,
            "caller_phone": phone,
            "caller_email": email,
            "notes": notes,
        },
        "message": f"Appointment successfully scheduled for {caller_name} on {date} at {time_str}. Confirmation ID: {confirmation_id}.",
    }
