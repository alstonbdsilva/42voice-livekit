"""Orchestration of the legacy partner-client migration (partner-design.md section 4).

All SQL is in ``api/db/partner_migration_client.py``; this module decides who is
migrated, enforces the preconditions, and runs the post-commit trial.
"""

import uuid
from typing import Optional

from loguru import logger

import api.services.telephony.providers  # noqa: F401  -- registers providers
from api import constants
from api.db import db_client
from api.services.billing.trial import start_trial
from api.services.storage import get_storage_for_backend, storage_fs
from api.services.telephony import registry

# Providers holding a live connection per configuration: never cloned (4.3).
PERSISTENT_CONNECTION_PROVIDERS = {"ari"}


class MigrationRefused(Exception):
    pass


def account_fields() -> dict[str, str]:
    """provider -> credential field inbound routing keys on."""
    return {s.name: s.account_id_credential_field for s in registry.all_specs() if s.account_id_credential_field}


async def copy_s3_object(backend: Optional[str], src: str, dst: str) -> bool:
    storage = get_storage_for_backend(backend) if backend else storage_fs
    return await storage.acopy_file(src, dst)


async def migrate(
    *,
    execute: bool,
    partner_org_id: Optional[int] = None,
    no_trial: bool = False,
    copy_object=copy_s3_object,
) -> dict:
    """Dry-run (default) or execute. Each client is its own transaction."""
    if execute and partner_org_id is None:
        raise MigrationRefused("--execute needs --partner-org (one partner at a time)")
    auth_ok = constants.AUTH_PROVIDER == "local"
    if execute and not auth_ok:
        raise MigrationRefused(
            f"AUTH_PROVIDER is {constants.AUTH_PROVIDER!r}: the Stack path re-adds users to their "
            "old org on every request. Execute only runs with AUTH_PROVIDER=local."
        )
    batch_id = uuid.uuid4()
    out: dict = {"batch_id": str(batch_id), "mode": "execute" if execute else "dry_run", "partners": []}
    if not auth_ok:
        out["warning"] = f"AUTH_PROVIDER={constants.AUTH_PROVIDER}: execute would be refused"
    fields = account_fields()
    for pid in await db_client.list_partner_orgs_for_migration(partner_org_id):
        prep: dict = {"partner_org_id": pid, **await db_client.partner_migration_notes(pid)}
        out["partners"].append(prep)
        blockers = await db_client.partner_migration_blockers(pid)
        if blockers:
            prep["blockers"] = blockers
            if execute:
                prep["status"] = "refused"
                continue
        prep["clients"] = []
        for user in await db_client.list_partner_migration_candidates(pid):
            rep = await db_client.migrate_partner_client(
                partner_org_id=pid,
                user_id=user["id"],
                batch_id=batch_id,
                dry_run=not execute,
                account_fields=fields,
                persistent_providers=PERSISTENT_CONNECTION_PROVIDERS,
                copy_object=copy_object,
            )
            if rep["status"] == "migrated":
                if no_trial:
                    rep["trial"] = "skipped (--no-trial)"
                elif not user["email"]:
                    rep["trial"] = "skipped (user has no email)"
                else:
                    rep["trial"] = await start_trial(rep["client_org_id"], user["email"], user_id=user["id"])
            logger.info("partner {} user {}: {}", pid, user["id"], rep["status"])
            prep["clients"].append(rep)
    return out


async def rollback(batch_id: uuid.UUID, client_org_id: Optional[int] = None) -> list[dict]:
    return [
        await db_client.rollback_partner_client(batch_id, c)
        for c in await db_client.list_migration_batch_clients(batch_id, client_org_id)
    ]


async def verify(partner_org_id: Optional[int] = None) -> list[str]:
    return await db_client.verify_partner_migration(account_fields(), partner_org_id)
