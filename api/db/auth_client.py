import uuid
from datetime import datetime

from sqlalchemy import func, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.future import select

from api.db.base_client import BaseDBClient
from api.db.models import AuthOtpChallengeModel, UserIdentityModel, UserModel


class AuthClient(BaseDBClient):
    """Email sign-in codes and linked OAuth identities."""

    async def create_otp_challenge(
        self,
        *,
        challenge_id: uuid.UUID,
        email: str,
        purpose: str,
        code_hash: str,
        expires_at: datetime,
        ip: str | None,
        user_agent: str | None,
        pending_name: str | None = None,
        pending_password_hash: str | None = None,
    ) -> None:
        async with self.async_session() as session:
            session.add(
                AuthOtpChallengeModel(
                    id=challenge_id,
                    email=email.lower(),
                    purpose=purpose,
                    code_hash=code_hash,
                    expires_at=expires_at,
                    ip=ip,
                    user_agent=user_agent,
                    pending_name=pending_name,
                    pending_password_hash=pending_password_hash,
                )
            )
            await session.commit()

    async def get_otp_challenge(
        self, challenge_id: uuid.UUID
    ) -> AuthOtpChallengeModel | None:
        async with self.async_session() as session:
            return await session.get(AuthOtpChallengeModel, challenge_id)

    async def claim_otp_attempt(self, challenge_id: uuid.UUID) -> int | None:
        """Count one verify attempt before the code is compared.

        Atomic, so parallel guesses can't exceed max_attempts. Returns the new
        attempt count, or None if the challenge is used, expired or locked.
        """
        async with self.async_session() as session:
            result = await session.execute(
                update(AuthOtpChallengeModel)
                .where(
                    AuthOtpChallengeModel.id == challenge_id,
                    AuthOtpChallengeModel.consumed_at.is_(None),
                    AuthOtpChallengeModel.expires_at > func.now(),
                    AuthOtpChallengeModel.attempts
                    < AuthOtpChallengeModel.max_attempts,
                )
                .values(attempts=AuthOtpChallengeModel.attempts + 1)
                .returning(AuthOtpChallengeModel.attempts)
            )
            attempts = result.scalar_one_or_none()
            await session.commit()
            return attempts

    async def consume_otp_challenge(self, challenge_id: uuid.UUID) -> bool:
        """Mark the challenge used. False if someone else used it first."""
        async with self.async_session() as session:
            result = await session.execute(
                update(AuthOtpChallengeModel)
                .where(
                    AuthOtpChallengeModel.id == challenge_id,
                    AuthOtpChallengeModel.consumed_at.is_(None),
                )
                .values(consumed_at=func.now())
                .returning(AuthOtpChallengeModel.id)
            )
            consumed = result.scalar_one_or_none() is not None
            await session.commit()
            return consumed

    async def mark_user_email_verified(
        self, user_id: int, *, clear_password: bool = False
    ) -> None:
        """Set email_verified_at if unset. clear_password drops a password that
        was set before anyone proved the email, in the same update."""
        values = {"email_verified_at": func.now()}
        if clear_password:
            values["password_hash"] = None
        async with self.async_session() as session:
            await session.execute(
                update(UserModel)
                .where(UserModel.id == user_id, UserModel.email_verified_at.is_(None))
                .values(**values)
            )
            await session.commit()

    async def get_user_identity(
        self, provider: str, provider_subject: str
    ) -> UserIdentityModel | None:
        async with self.async_session() as session:
            result = await session.execute(
                select(UserIdentityModel).where(
                    UserIdentityModel.provider == provider,
                    UserIdentityModel.provider_subject == provider_subject,
                )
            )
            return result.scalars().first()

    async def create_user_identity(
        self, *, user_id: int, provider: str, provider_subject: str, email: str | None
    ) -> bool:
        """Insert the link. False if (provider, subject) was already linked."""
        async with self.async_session() as session:
            result = await session.execute(
                insert(UserIdentityModel)
                .values(
                    user_id=user_id,
                    provider=provider,
                    provider_subject=provider_subject,
                    email=email,
                )
                .on_conflict_do_nothing(
                    constraint="uq_user_identities_provider_subject"
                )
                .returning(UserIdentityModel.id)
            )
            inserted = result.scalar_one_or_none() is not None
            await session.commit()
            return inserted
