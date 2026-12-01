from datetime import UTC, datetime
from typing import Optional

from sqlalchemy import delete, select

from api.db.base_client import BaseDBClient
from api.db.models import CalendarConnectionModel


class CalendarConnectionClient(BaseDBClient):
    """Database operations for users' connected external calendars."""

    async def get_calendar_connection(
        self, user_id: int, provider: str = "google"
    ) -> Optional[CalendarConnectionModel]:
        async with self.async_session() as session:
            result = await session.execute(
                select(CalendarConnectionModel).where(
                    CalendarConnectionModel.user_id == user_id,
                    CalendarConnectionModel.provider == provider,
                )
            )
            return result.scalars().first()

    async def upsert_calendar_connection(
        self,
        *,
        user_id: int,
        organization_id: Optional[int],
        account_email: Optional[str],
        access_token_enc: Optional[str],
        refresh_token_enc: Optional[str],
        token_expires_at: Optional[datetime],
        calendar_id: str,
        calendar_name: Optional[str],
        time_zone: Optional[str],
        provider: str = "google",
    ) -> CalendarConnectionModel:
        """Create or replace the user's connection (reconnecting resets status)."""
        async with self.async_session() as session:
            result = await session.execute(
                select(CalendarConnectionModel).where(
                    CalendarConnectionModel.user_id == user_id,
                    CalendarConnectionModel.provider == provider,
                )
            )
            conn = result.scalars().first()
            if conn is None:
                conn = CalendarConnectionModel(user_id=user_id, provider=provider)
                session.add(conn)
            conn.organization_id = organization_id
            conn.account_email = account_email
            conn.access_token_enc = access_token_enc
            # Google only returns a refresh token on first consent; keep the old
            # one if this response didn't include a new one.
            if refresh_token_enc:
                conn.refresh_token_enc = refresh_token_enc
            conn.token_expires_at = token_expires_at
            conn.calendar_id = calendar_id
            conn.calendar_name = calendar_name
            conn.time_zone = time_zone
            conn.status = "active"
            conn.last_error = None
            conn.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(conn)
            return conn

    async def update_calendar_tokens(
        self,
        connection_id: int,
        *,
        access_token_enc: str,
        token_expires_at: Optional[datetime],
        refresh_token_enc: Optional[str] = None,
    ) -> None:
        async with self.async_session() as session:
            result = await session.execute(
                select(CalendarConnectionModel).where(
                    CalendarConnectionModel.id == connection_id
                )
            )
            conn = result.scalars().first()
            if conn is None:
                return
            conn.access_token_enc = access_token_enc
            conn.token_expires_at = token_expires_at
            if refresh_token_enc:
                conn.refresh_token_enc = refresh_token_enc
            conn.status = "active"
            conn.last_error = None
            conn.updated_at = datetime.now(UTC)
            await session.commit()

    async def set_calendar_selection(
        self,
        user_id: int,
        *,
        calendar_id: str,
        calendar_name: Optional[str],
        time_zone: Optional[str],
        provider: str = "google",
    ) -> Optional[CalendarConnectionModel]:
        async with self.async_session() as session:
            result = await session.execute(
                select(CalendarConnectionModel).where(
                    CalendarConnectionModel.user_id == user_id,
                    CalendarConnectionModel.provider == provider,
                )
            )
            conn = result.scalars().first()
            if conn is None:
                return None
            conn.calendar_id = calendar_id
            conn.calendar_name = calendar_name
            conn.time_zone = time_zone
            conn.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(conn)
            return conn

    async def set_calendar_status(
        self, connection_id: int, status: str, last_error: Optional[str] = None
    ) -> None:
        async with self.async_session() as session:
            result = await session.execute(
                select(CalendarConnectionModel).where(
                    CalendarConnectionModel.id == connection_id
                )
            )
            conn = result.scalars().first()
            if conn is None:
                return
            conn.status = status
            conn.last_error = (last_error or None) and last_error[:500]
            conn.updated_at = datetime.now(UTC)
            await session.commit()

    async def delete_calendar_connection(
        self, user_id: int, provider: str = "google"
    ) -> None:
        async with self.async_session() as session:
            await session.execute(
                delete(CalendarConnectionModel).where(
                    CalendarConnectionModel.user_id == user_id,
                    CalendarConnectionModel.provider == provider,
                )
            )
            await session.commit()
