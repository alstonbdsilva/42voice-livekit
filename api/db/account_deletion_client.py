"""Safe deletion of users and partner organizations.

A plain ``DELETE FROM users`` fails because many tables point at a user or an
organization with a foreign key (organization_users, workflows, campaigns,
created_by columns, ...). This client walks the foreign-key graph from the
SQLAlchemy metadata and clears every dependent row first, inside a single
transaction, so a failure leaves the database untouched.

Rules:
  * Deleting a USER keeps the data that user created. Nullable links (for
    example ``workflows.user_id``) are set to NULL, required ``created_by``
    links are handed to another account (the admin doing the delete), and the
    user's membership / personal configuration rows are removed.
  * Deleting an ORGANIZATION removes everything that belongs to it
    (workflows, runs, campaigns, phone numbers, ...), then its non-superuser
    users.
"""

from typing import Callable, Iterable

from sqlalchemy import delete, select, text, update
from sqlalchemy.sql.schema import Column, Table

from api.db.base_client import BaseDBClient
from api.db.models import Base

# Policy answers: what to do with rows in a child table that point at a row we
# are about to delete.
_NULL = "null"
_DELETE = "delete"
_REASSIGN = "reassign"

# Tables whose rows belong personally to one user. They are removed with the
# user, never handed to another account (that would give someone else the
# user's connected-calendar tokens).
_OWNED_BY_USER = {"user_configurations", "calendar_connections"}


def _incoming_columns(table: Table) -> Iterable[Column]:
    """Every column in the schema that has a foreign key pointing at ``table``."""
    for other in Base.metadata.tables.values():
        for fk in other.foreign_keys:
            if fk.column.table is table:
                yield fk.parent


async def _allow_ledger_purge(session) -> None:
    """Lift the ledger append-only triggers for this transaction only."""
    await session.execute(text("SET LOCAL voice42.ledger_purge = 'on'"))


async def _delete_rows(
    session,
    table: Table,
    cond,
    policy: Callable[[Table, Column], str],
    reassign_to: int | None,
    _path: tuple = (),
) -> None:
    """Delete rows of ``table`` matching ``cond`` after clearing their dependents."""
    for child_col in _incoming_columns(table):
        child = child_col.table
        referenced = next(
            fk.column for fk in child_col.foreign_keys if fk.column.table is table
        )
        child_cond = child_col.in_(select(referenced).where(cond))

        if child is table:
            # Self reference (e.g. parent folder): unlink instead of recursing.
            if child_col.nullable:
                await session.execute(
                    update(child).where(child_cond).values({child_col.name: None})
                )
            continue

        action = policy(child, child_col)
        if action == _NULL and child_col.nullable:
            await session.execute(
                update(child).where(child_cond).values({child_col.name: None})
            )
        elif action == _REASSIGN and reassign_to is not None:
            await session.execute(
                update(child).where(child_cond).values({child_col.name: reassign_to})
            )
        else:
            key = (table.name, child.name, child_col.name)
            if key in _path:
                continue  # cycle guard
            await _delete_rows(
                session, child, child_cond, policy, reassign_to, _path + (key,)
            )

    await session.execute(delete(table).where(cond))


class AccountDeletionClient(BaseDBClient):
    async def delete_user_account(self, user_id: int, reassign_to: int) -> None:
        """Delete a user, keeping everything they created.

        ``reassign_to`` is the account that takes over required ``created_by``
        links (campaigns, tools, recordings, ...).
        """
        users = Base.metadata.tables["users"]

        def policy(child: Table, col: Column) -> str:
            # Membership and personal settings die with the user.
            if col.primary_key or child.name in _OWNED_BY_USER:
                return _DELETE
            if col.nullable:
                return _NULL
            return _REASSIGN

        async with self.async_session() as session:
            async with session.begin():
                await _allow_ledger_purge(session)
                await _delete_rows(
                    session, users, users.c.id == user_id, policy, reassign_to
                )

    async def delete_organization_account(
        self, organization_id: int, reassign_to: int
    ) -> None:
        """Delete a partner organization, all of its data and its non-superuser users."""
        orgs = Base.metadata.tables["organizations"]
        users = Base.metadata.tables["users"]
        members = Base.metadata.tables["organization_users"]

        def policy(child: Table, col: Column) -> str:
            # Users are removed separately below; just detach them here.
            if child is users:
                return _NULL
            return _DELETE

        async with self.async_session() as session:
            async with session.begin():
                await _allow_ledger_purge(session)
                # Collect the people to remove before their membership rows go.
                member_ids = (
                    await session.execute(
                        select(members.c.user_id).where(
                            members.c.organization_id == organization_id
                        )
                    )
                ).scalars().all()
                selected_ids = (
                    await session.execute(
                        select(users.c.id).where(
                            users.c.selected_organization_id == organization_id
                        )
                    )
                ).scalars().all()
                candidate_ids = set(member_ids) | set(selected_ids)
                doomed_user_ids: list[int] = []
                if candidate_ids:
                    doomed_user_ids = list(
                        (
                            await session.execute(
                                select(users.c.id).where(
                                    users.c.id.in_(candidate_ids),
                                    users.c.is_superuser.isnot(True),
                                    users.c.id != reassign_to,
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )

                await _delete_rows(
                    session,
                    orgs,
                    orgs.c.id == organization_id,
                    policy,
                    reassign_to,
                )

                def user_policy(child: Table, col: Column) -> str:
                    if col.primary_key or child.name in _OWNED_BY_USER:
                        return _DELETE
                    if col.nullable:
                        return _NULL
                    return _REASSIGN

                for uid in doomed_user_ids:
                    await _delete_rows(
                        session, users, users.c.id == uid, user_policy, reassign_to
                    )
