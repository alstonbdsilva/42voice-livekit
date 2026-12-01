import secrets
import uuid
from datetime import UTC, datetime
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.base_client import BaseDBClient
from api.db.models import AppointmentModel


class AppointmentClient(BaseDBClient):
    """Database client operations for calendar appointments."""

    async def list_appointments(
        self,
        date: Optional[str] = None,
        status: Optional[str] = None,
        organization_id: Optional[int] = None,
        user_id: Optional[int] = None,
        all_owners: bool = True,
    ) -> List[AppointmentModel]:
        """List appointments.

        ``all_owners`` defaults to True so existing callers keep their behavior.
        Pass ``all_owners=False`` to restrict to ``organization_id`` / ``user_id``;
        with neither given, nothing is returned (never another tenant's rows).
        """
        if not all_owners and organization_id is None and user_id is None:
            return []
        async with self.async_session() as session:
            query = select(AppointmentModel).order_by(
                AppointmentModel.date.desc(), AppointmentModel.time.asc()
            )
            if date:
                query = query.filter(AppointmentModel.date == date)
            if status:
                query = query.filter(AppointmentModel.status == status)
            if not all_owners:
                if organization_id is not None:
                    query = query.filter(
                        AppointmentModel.organization_id == organization_id
                    )
                if user_id is not None:
                    query = query.filter(AppointmentModel.user_id == user_id)
            result = await session.execute(query)
            return list(result.scalars().all())

    async def list_user_appointments_on_date(
        self, user_id: int, date: str
    ) -> List[AppointmentModel]:
        """A user's bookings on one day (used to detect double booking)."""
        async with self.async_session() as session:
            result = await session.execute(
                select(AppointmentModel).where(
                    AppointmentModel.user_id == user_id,
                    AppointmentModel.date == date,
                )
            )
            return list(result.scalars().all())

    async def set_appointment_google_sync(
        self,
        appointment_id: int,
        *,
        event_id: Optional[str],
        status: Optional[str],
        error: Optional[str] = None,
        provider: str = "google",
    ) -> None:
        """Record the state of this booking's mirror in one provider's calendar.

        (Named for Google, the first provider; ``provider`` picks the columns.)
        """
        async with self.async_session() as session:
            result = await session.execute(
                select(AppointmentModel).where(AppointmentModel.id == appointment_id)
            )
            apt = result.scalars().first()
            if apt is None:
                return
            clipped = (error or None) and error[:500]
            if provider == "microsoft":
                apt.microsoft_event_id = event_id
                apt.microsoft_sync_status = status
                apt.microsoft_sync_error = clipped
            else:
                apt.google_event_id = event_id
                apt.google_sync_status = status
                apt.google_sync_error = clipped
            await session.commit()

    async def list_appointments_for_scope(
        self,
        date_from: str,
        date_to: str,
        organization_id: Optional[int] = None,
        user_id: Optional[int] = None,
        all_owners: bool = False,
    ) -> List[AppointmentModel]:
        """Appointments in ``[date_from, date_to]`` (YYYY-MM-DD, inclusive).

        ``all_owners`` is for super admins (includes unowned legacy rows).
        Otherwise rows are restricted to ``organization_id`` and, for clients,
        to their own ``user_id``. With neither given nothing is returned, so a
        caller can never read another tenant's bookings by omission.
        """
        if not all_owners and organization_id is None and user_id is None:
            return []
        async with self.async_session() as session:
            query = select(AppointmentModel).where(
                AppointmentModel.date >= date_from,
                AppointmentModel.date <= date_to,
            )
            if not all_owners:
                if organization_id is not None:
                    query = query.where(
                        AppointmentModel.organization_id == organization_id
                    )
                if user_id is not None:
                    query = query.where(AppointmentModel.user_id == user_id)
            result = await session.execute(
                query.order_by(AppointmentModel.date.asc(), AppointmentModel.time.asc())
            )
            return list(result.scalars().all())

    async def get_appointment_by_uuid(
        self,
        appointment_uuid: str,
    ) -> Optional[AppointmentModel]:
        async with self.async_session() as session:
            query = select(AppointmentModel).filter(
                AppointmentModel.appointment_uuid == appointment_uuid
            )
            result = await session.execute(query)
            return result.scalars().first()

    async def create_appointment(
        self,
        caller_name: str,
        date: str,
        time: str,
        caller_phone: Optional[str] = None,
        caller_email: Optional[str] = None,
        agent_name: str = "Voice Agent",
        title: str = "Appointment",
        duration: int = 30,
        status: str = "confirmed",
        notes: Optional[str] = None,
        source: str = "Voice Agent",
        confirmation_id: Optional[str] = None,
        organization_id: Optional[int] = None,
        user_id: Optional[int] = None,
    ) -> AppointmentModel:
        if not confirmation_id:
            confirmation_id = f"APT-{secrets.randbelow(900000) + 100000}"

        appointment = AppointmentModel(
            appointment_uuid=str(uuid.uuid4()),
            confirmation_id=confirmation_id,
            caller_name=caller_name,
            caller_phone=caller_phone,
            caller_email=caller_email,
            agent_name=agent_name,
            title=title,
            date=date,
            time=time,
            duration=duration,
            status=status,
            notes=notes,
            source=source,
            organization_id=organization_id,
            user_id=user_id,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )

        async with self.async_session() as session:
            session.add(appointment)
            await session.commit()
            await session.refresh(appointment)
            return appointment

    async def update_appointment(
        self,
        appointment_uuid: str,
        status: Optional[str] = None,
        date: Optional[str] = None,
        time: Optional[str] = None,
        notes: Optional[str] = None,
        caller_name: Optional[str] = None,
        caller_phone: Optional[str] = None,
        caller_email: Optional[str] = None,
    ) -> Optional[AppointmentModel]:
        async with self.async_session() as session:
            query = select(AppointmentModel).filter(
                AppointmentModel.appointment_uuid == appointment_uuid
            )
            result = await session.execute(query)
            appointment = result.scalars().first()
            if not appointment:
                return None

            if status is not None:
                appointment.status = status
            if date is not None:
                appointment.date = date
            if time is not None:
                appointment.time = time
            if notes is not None:
                appointment.notes = notes
            if caller_name is not None:
                appointment.caller_name = caller_name
            if caller_phone is not None:
                appointment.caller_phone = caller_phone
            if caller_email is not None:
                appointment.caller_email = caller_email

            appointment.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(appointment)
            return appointment

    async def delete_appointment(
        self,
        appointment_uuid: str,
    ) -> bool:
        async with self.async_session() as session:
            query = select(AppointmentModel).filter(
                AppointmentModel.appointment_uuid == appointment_uuid
            )
            result = await session.execute(query)
            appointment = result.scalars().first()
            if not appointment:
                return False
            await session.delete(appointment)
            await session.commit()
            return True
