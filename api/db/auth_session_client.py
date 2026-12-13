import uuid
from datetime import datetime

from sqlalchemy import func, update
from sqlalchemy.future import select

from api.db.base_client import BaseDBClient
from api.db.models import TrustedDeviceModel, UserModel, UserSessionModel


class AuthSessionClient(BaseDBClient):
    """Trusted devices and refresh-token sessions. Everything is scoped by
    user_id: these rows belong to a person, not an organization."""

    # --- trusted devices ---------------------------------------------------

    async def create_trusted_device(
        self,
        *,
        user_id: int,
        device_token_hash: str,
        label: str | None,
        ip: str | None,
        country: str | None,
        expires_at: datetime,
    ) -> uuid.UUID:
        device_id = uuid.uuid4()
        async with self.async_session() as session:
            session.add(
                TrustedDeviceModel(
                    id=device_id,
                    user_id=user_id,
                    device_token_hash=device_token_hash,
                    label=label,
                    first_ip=ip,
                    last_ip=ip,
                    last_country=country,
                    expires_at=expires_at,
                )
            )
            await session.commit()
        return device_id

    async def find_trusted_device(
        self, user_id: int, device_token_hash: str
    ) -> TrustedDeviceModel | None:
        """Newest not-revoked row for this user and browser (may be expired)."""
        async with self.async_session() as session:
            result = await session.execute(
                select(TrustedDeviceModel)
                .where(
                    TrustedDeviceModel.user_id == user_id,
                    TrustedDeviceModel.device_token_hash == device_token_hash,
                    TrustedDeviceModel.revoked_at.is_(None),
                )
                .order_by(TrustedDeviceModel.created_at.desc())
                .limit(1)
            )
            return result.scalars().first()

    async def touch_trusted_device(
        self,
        device_id: uuid.UUID,
        *,
        ip: str | None,
        country: str | None,
        expires_at: datetime,
    ) -> None:
        values = {"last_seen_at": func.now(), "expires_at": expires_at, "last_ip": ip}
        if country:
            values["last_country"] = country
        async with self.async_session() as session:
            await session.execute(
                update(TrustedDeviceModel)
                .where(TrustedDeviceModel.id == device_id)
                .values(**values)
            )
            await session.commit()

    async def revoke_trusted_devices(
        self, user_id: int, *, device_id: uuid.UUID | None = None
    ) -> list[uuid.UUID]:
        """Revoke one device (device_id) or all of the user's devices.
        Returns the ids that were revoked by this call."""
        query = update(TrustedDeviceModel).where(
            TrustedDeviceModel.user_id == user_id,
            TrustedDeviceModel.revoked_at.is_(None),
        )
        if device_id is not None:
            query = query.where(TrustedDeviceModel.id == device_id)
        async with self.async_session() as session:
            result = await session.execute(
                query.values(revoked_at=func.now()).returning(TrustedDeviceModel.id)
            )
            ids = list(result.scalars().all())
            await session.commit()
            return ids

    async def list_trusted_devices(self, user_id: int) -> list[TrustedDeviceModel]:
        async with self.async_session() as session:
            result = await session.execute(
                select(TrustedDeviceModel)
                .where(
                    TrustedDeviceModel.user_id == user_id,
                    TrustedDeviceModel.revoked_at.is_(None),
                    TrustedDeviceModel.expires_at > func.now(),
                )
                .order_by(TrustedDeviceModel.last_seen_at.desc())
            )
            return list(result.scalars().all())

    # --- sessions ----------------------------------------------------------

    async def create_user_session(
        self,
        *,
        user_id: int,
        refresh_token_hash: str,
        trusted_device_id: uuid.UUID | None,
        ip: str | None,
        user_agent: str | None,
        expires_at: datetime,
    ) -> uuid.UUID:
        """Start a new family. The first row's id doubles as the family id."""
        sid = uuid.uuid4()
        async with self.async_session() as session:
            session.add(
                UserSessionModel(
                    id=sid,
                    family_id=sid,
                    user_id=user_id,
                    refresh_token_hash=refresh_token_hash,
                    trusted_device_id=trusted_device_id,
                    ip=ip,
                    user_agent=user_agent,
                    expires_at=expires_at,
                )
            )
            await session.commit()
        return sid

    async def get_user_session(self, sid: uuid.UUID) -> UserSessionModel | None:
        async with self.async_session() as session:
            return await session.get(UserSessionModel, sid)

    async def get_user_session_by_refresh_hash(
        self, refresh_token_hash: str
    ) -> UserSessionModel | None:
        async with self.async_session() as session:
            result = await session.execute(
                select(UserSessionModel).where(
                    UserSessionModel.refresh_token_hash == refresh_token_hash
                )
            )
            return result.scalars().first()

    async def rotate_user_session(
        self,
        old_sid: uuid.UUID,
        *,
        refresh_token_hash: str,
        ip: str | None,
        user_agent: str | None,
        expires_at: datetime,
    ) -> uuid.UUID | None:
        """Mark old_sid replaced and add the next generation, atomically.

        None if old_sid was already replaced, revoked or expired (e.g. a
        parallel refresh won the race).
        """
        async with self.async_session() as session:
            result = await session.execute(
                update(UserSessionModel)
                .where(
                    UserSessionModel.id == old_sid,
                    UserSessionModel.replaced_at.is_(None),
                    UserSessionModel.revoked_at.is_(None),
                    UserSessionModel.expires_at > func.now(),
                )
                .values(replaced_at=func.now())
                .returning(
                    UserSessionModel.user_id,
                    UserSessionModel.family_id,
                    UserSessionModel.trusted_device_id,
                )
            )
            old = result.first()
            if old is None:
                await session.rollback()
                return None
            sid = uuid.uuid4()
            session.add(
                UserSessionModel(
                    id=sid,
                    user_id=old.user_id,
                    family_id=old.family_id,
                    trusted_device_id=old.trusted_device_id,
                    refresh_token_hash=refresh_token_hash,
                    ip=ip,
                    user_agent=user_agent,
                    expires_at=expires_at,
                )
            )
            await session.commit()
            return sid

    async def revoke_user_sessions(
        self,
        user_id: int,
        *,
        family_id: uuid.UUID | None = None,
        trusted_device_id: uuid.UUID | None = None,
        except_family_id: uuid.UUID | None = None,
    ) -> list[tuple[uuid.UUID, datetime]]:
        """Revoke every generation of the matching families of this user.

        Returns (sid, created_at) of the rows revoked by this call, so the
        caller can push the recent ones (live access tokens) to the cache.
        """
        query = update(UserSessionModel).where(
            UserSessionModel.user_id == user_id,
            UserSessionModel.revoked_at.is_(None),
        )
        if family_id is not None:
            query = query.where(UserSessionModel.family_id == family_id)
        if trusted_device_id is not None:
            query = query.where(UserSessionModel.trusted_device_id == trusted_device_id)
        if except_family_id is not None:
            query = query.where(UserSessionModel.family_id != except_family_id)
        async with self.async_session() as session:
            result = await session.execute(
                query.values(revoked_at=func.now()).returning(
                    UserSessionModel.id, UserSessionModel.created_at
                )
            )
            rows = [(r.id, r.created_at) for r in result.all()]
            await session.commit()
            return rows

    async def list_user_sessions(self, user_id: int) -> list[UserSessionModel]:
        """The live generation of each of the user's sessions."""
        async with self.async_session() as session:
            result = await session.execute(
                select(UserSessionModel)
                .where(
                    UserSessionModel.user_id == user_id,
                    UserSessionModel.revoked_at.is_(None),
                    UserSessionModel.replaced_at.is_(None),
                    UserSessionModel.expires_at > func.now(),
                )
                .order_by(UserSessionModel.last_used_at.desc())
            )
            return list(result.scalars().all())

    async def set_user_tokens_valid_after(self, user_id: int) -> None:
        async with self.async_session() as session:
            await session.execute(
                update(UserModel)
                .where(UserModel.id == user_id)
                .values(tokens_valid_after=func.now())
            )
            await session.commit()
