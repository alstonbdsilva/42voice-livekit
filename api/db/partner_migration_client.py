"""SQL for moving legacy partner clients into their own orgs (partner-design.md section 4).

Each client is migrated in ONE transaction (``migrate_partner_client``). Every
touched row is written to ``org_migration_log`` with its old and new values, so
``rollback_partner_client`` can replay the batch in reverse. JSON columns are
read and written as text so a rollback restores them byte for byte.

S3 objects are copied through a caller-supplied ``copy_object`` coroutine just
before commit: if a copy fails the client's transaction rolls back, and a
committed row never points at an object that does not exist (an orphan object
from a failed commit is harmless).
"""

import json
import re
import uuid
from collections import Counter
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import JSON, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import insert

from api.db.account_deletion_client import _allow_ledger_purge
from api.db.base_client import BaseDBClient
from api.db.models import Base, BillingAccountModel

CopyObject = Callable[[Optional[str], str, str], Awaitable[bool]]

_T = Base.metadata.tables
_PG = postgresql.dialect()

# Tables whose log rows are keyed by a column other than ``id``.
_LOG_KEY = {"knowledge_base_chunks": "document_id"}

_WF_JSON = ("workflow_definition", "workflow_configurations", "template_context_variables")
_DEF_JSON = ("workflow_json", "workflow_configurations", "template_context_variables")

# Copied so agents behave the same; Langfuse, legacy telephony and the
# concurrency limit are deliberately not copied (design 4.3).
_COPIED_ORG_CONFIG_KEYS = ("MODEL_CONFIGURATION_V2", "ORGANIZATION_PREFERENCES")

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_QUOTED_TOKEN_RE = re.compile(r'"([A-Za-z0-9_-]{4,64})"')


class MigrationSkip(Exception):
    """Abort one client's transaction; the client is reported, not migrated."""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


class _DryRunDone(Exception):
    pass


def _is_json(table: str, col: str) -> bool:
    return isinstance(_T[table].c[col].type, JSON)


def _param(table: str, col: str, name: str) -> str:
    col_type = _T[table].c[col].type
    if isinstance(col_type, JSON):
        # Via TEXT so the asyncpg json codec cannot re-encode the string.
        return f"CAST(CAST(:{name} AS TEXT) AS {col_type.compile(dialect=_PG)})"
    return f"CAST(:{name} AS {col_type.compile(dialect=_PG)})"


def _read(table: str, col: str) -> str:
    return f"{col}::text AS {col}" if _is_json(table, col) else col


class _Ctx:
    def __init__(self, batch_id, partner_org_id, user_id):
        self.batch_id = batch_id
        self.partner = partner_org_id
        self.user = user_id
        self.client: Optional[int] = None
        self.log: list[dict] = []
        self.counts: Counter = Counter()
        self.copies: list[dict] = []
        self.notes: list[str] = []
        self.s3: list[tuple[Optional[str], str, str]] = []

    def add(self, table, pk, action, old=None, new=None):
        self.log.append(
            {"table_name": table, "row_pk": str(pk), "action": action,
             "old_value": old, "new_value": new}
        )
        self.counts[f"{action}:{table}"] += 1


class PartnerMigrationClient(BaseDBClient):
    # ------------------------------------------------------------------ helpers
    async def _rows(self, s, sql: str, **params) -> list[dict]:
        return [dict(r) for r in (await s.execute(text(sql), params)).mappings().all()]

    async def _update(self, s, table: str, key_col: str, key, values: dict) -> None:
        sets = ", ".join(f"{c} = {_param(table, c, 'v_' + c)}" for c in values)
        params = {f"v_{c}": v for c, v in values.items()}
        await s.execute(
            text(f"UPDATE {table} SET {sets} WHERE {key_col} = :k"), {"k": key, **params}
        )

    async def _move(self, s, ctx: _Ctx, table: str, pk, values: dict) -> None:
        """Update ``values`` on one row (or a child set, see _LOG_KEY) and log old/new."""
        key_col = _LOG_KEY.get(table, "id")
        cols = list(values)
        rows = await self._rows(
            s,
            f"SELECT {', '.join(_read(table, c) for c in cols)} FROM {table} "
            f"WHERE {key_col} = :k LIMIT 1",
            k=pk,
        )
        if not rows:
            return
        await self._update(s, table, key_col, pk, values)
        ctx.add(table, pk, "move", rows[0], values)

    async def _copy(self, s, table: str, where: str, params: dict, overrides: dict) -> list[int]:
        """INSERT ... SELECT copy of matching rows with ``overrides``; returns new ids."""
        cols = [c.name for c in _T[table].columns if c.name != "id"]
        exprs = [_param(table, c, "o_" + c) if c in overrides else c for c in cols]
        res = await s.execute(
            text(
                f"INSERT INTO {table} ({', '.join(cols)}) SELECT {', '.join(exprs)} "
                f"FROM {table} WHERE {where} RETURNING id"
            ),
            {**params, **{f"o_{c}": v for c, v in overrides.items()}},
        )
        return [r[0] for r in res.all()]

    async def _copy_one(self, s, ctx: _Ctx, table: str, pk: int, overrides: dict, label: str) -> int:
        new_id = (await self._copy(s, table, "id = :src", {"src": pk}, overrides))[0]
        ctx.add(table, new_id, "copy", {"source_id": pk}, {"organization_id": overrides.get("organization_id")})
        ctx.copies.append({"table": table, "source_id": pk, "new_id": new_id, "what": label})
        return new_id

    def _rekey(self, ctx: _Ctx, backend, key: Optional[str], prefix: str, new_tail: Optional[str] = None):
        """New storage key under the client prefix, queueing the S3 copy. None = unchanged."""
        old = f"{prefix}/{ctx.partner}/"
        if not key or not key.startswith(old):
            return None
        rest = key[len(old):]
        if new_tail is not None:
            rest = new_tail
        new = f"{prefix}/{ctx.client}/{rest}"
        ctx.s3.append((backend, key, new))
        return new

    # --------------------------------------------------------------- discovery
    async def list_partner_orgs_for_migration(self, partner_org_id: Optional[int] = None) -> list[int]:
        async with self.async_session() as s:
            rows = await self._rows(
                s,
                "SELECT id FROM organizations WHERE org_type = 'partner' "
                "AND (CAST(:p AS INTEGER) IS NULL OR id = :p) ORDER BY id",
                p=partner_org_id,
            )
        return [r["id"] for r in rows]

    async def list_partner_migration_candidates(self, partner_org_id: int) -> list[dict]:
        """Normal users who are members of the partner org and not its creator (4.1)."""
        async with self.async_session() as s:
            return await self._rows(
                s,
                """
                SELECT u.id, u.email, u.provider_id
                FROM organization_users ou
                JOIN users u ON u.id = ou.user_id
                JOIN organizations o ON o.id = ou.organization_id
                WHERE o.id = :p AND o.org_type = 'partner' AND u.role = 'normal_user'
                  AND coalesce(u.is_superuser, false) = false
                  AND (o.created_by_user_id IS NULL OR o.created_by_user_id <> u.id)
                ORDER BY u.id
                """,
                p=partner_org_id,
            )

    async def partner_migration_blockers(self, partner_org_id: int) -> dict:
        """Calls or campaigns in flight: execute refuses while any is non-zero (4.2)."""
        async with self.async_session() as s:
            one = lambda sql: s.execute(text(sql), {"p": partner_org_id})  # noqa: E731
            campaigns = (await one(
                "SELECT count(*) FROM campaigns WHERE organization_id = :p "
                "AND state IN ('running', 'syncing')"
            )).scalar_one()
            queued = (await one(
                "SELECT count(*) FROM queued_runs q JOIN campaigns c ON c.id = q.campaign_id "
                "WHERE c.organization_id = :p AND q.state = 'processing'"
            )).scalar_one()
            held = (await one(
                "SELECT count(*) FROM usage_reservations WHERE organization_id = :p "
                "AND status = 'held'"
            )).scalar_one()
        return {k: v for k, v in {
            "running_campaigns": campaigns, "processing_queued_runs": queued,
            "held_reservations": held,
        }.items() if v}

    async def partner_migration_notes(self, partner_org_id: int) -> dict:
        """Partner-level report lines: agents that stay (creator unknown) and partner API keys."""
        async with self.async_session() as s:
            stays = await self._rows(
                s,
                """
                SELECT w.id, w.name, w.user_id FROM workflows w
                WHERE w.organization_id = :p AND (w.user_id IS NULL OR NOT EXISTS (
                    SELECT 1 FROM organization_users ou
                    WHERE ou.user_id = w.user_id AND ou.organization_id = :p))
                ORDER BY w.id
                """,
                p=partner_org_id,
            )
            keys = await self._rows(
                s,
                "SELECT id, name, key_prefix, created_by, last_used_at::text AS last_used_at "
                "FROM api_keys WHERE organization_id = :p AND archived_at IS NULL ORDER BY id",
                p=partner_org_id,
            )
        return {"workflows_creator_unknown_stay": stays, "partner_api_keys": keys}

    # ---------------------------------------------------------------- migrate
    async def migrate_partner_client(
        self,
        *,
        partner_org_id: int,
        user_id: int,
        batch_id: uuid.UUID,
        dry_run: bool,
        account_fields: dict[str, str],
        persistent_providers: set[str],
        copy_object: CopyObject,
    ) -> dict:
        """Move one client into its own org in one transaction (dry_run rolls back)."""
        ctx = _Ctx(batch_id, partner_org_id, user_id)
        report: dict[str, Any] = {"user_id": user_id, "partner_org_id": partner_org_id}
        try:
            async with self.async_session() as s:
                async with s.begin():
                    await self._migrate(s, ctx, report, account_fields, persistent_providers)
                    await self._write_log(s, ctx)
                    if dry_run:
                        raise _DryRunDone()
                    for backend, src, dst in ctx.s3:
                        if not await copy_object(backend, src, dst):
                            raise MigrationSkip("error", f"S3 copy failed: {src} -> {dst}")
            report["status"] = "migrated"
        except _DryRunDone:
            report["status"] = "dry_run"
        except MigrationSkip as e:
            report["status"], report["reason"] = e.status, e.reason
            return report
        report.update(
            client_org_id=ctx.client,
            counts=dict(sorted(ctx.counts.items())),
            copies=ctx.copies,
            s3_copies=[{"backend": b, "from": f, "to": t} for b, f, t in ctx.s3],
            notes=ctx.notes,
        )
        return report

    async def _migrate(self, s, ctx: _Ctx, report: dict, account_fields, persistent) -> None:
        p, u = ctx.partner, ctx.user
        org = await self._rows(
            s, "SELECT id, org_type, created_by_user_id FROM organizations WHERE id = :p FOR UPDATE", p=p
        )
        if not org or org[0]["org_type"] != "partner":
            raise MigrationSkip("error", "not a partner org")
        users = await self._rows(
            s,
            "SELECT id, email, provider_id, role, is_superuser, selected_organization_id "
            "FROM users WHERE id = :u FOR UPDATE",
            u=u,
        )
        if not users:
            raise MigrationSkip("error", "user not found")
        user = users[0]
        report["email"] = user["email"]
        sel = await self._rows(
            s, "SELECT partner_org_id FROM organizations WHERE id = :o", o=user["selected_organization_id"]
        )
        if sel and sel[0]["partner_org_id"] is not None:
            raise MigrationSkip("already_migrated", "selected org is already a client org")
        member = await self._rows(
            s, "SELECT 1 FROM organization_users WHERE user_id = :u AND organization_id = :p", u=u, p=p
        )
        if not member:
            raise MigrationSkip("already_migrated", "not a member of the partner org")
        if user["role"] != "normal_user" or user["is_superuser"] or org[0]["created_by_user_id"] == u:
            raise MigrationSkip("needs_manual", "not an eligible client (role/superuser/creator)")
        if not (user["provider_id"] or "").startswith("oss_"):
            raise MigrationSkip(
                "needs_manual",
                "Stack-auth user: get_user (Stack path) would undo the move; migrate manually",
            )
        other = await self._rows(
            s,
            "SELECT o.id FROM organization_users ou JOIN organizations o ON o.id = ou.organization_id "
            "WHERE ou.user_id = :u AND o.org_type = 'partner' AND o.id <> :p",
            u=u, p=p,
        )
        if other:
            raise MigrationSkip("needs_manual", f"also a member of partner org(s) {[r['id'] for r in other]}")
        provider_id = f"org_{user['provider_id']}"
        if await self._rows(s, "SELECT id FROM organizations WHERE provider_id = :x", x=provider_id):
            raise MigrationSkip("needs_manual", f"an org with provider_id {provider_id} already exists")

        # 1. Client org (3.1) and a fresh billing account (zero paid minutes).
        c = (await s.execute(text(
            "INSERT INTO organizations (provider_id, created_at, org_type, created_by_user_id, "
            "partner_org_id, partner_linked_at) "
            "VALUES (:x, now(), 'customer', :u, :p, now()) RETURNING id"
        ), {"x": provider_id, "u": u, "p": p})).scalar_one()
        ctx.client = c
        ctx.add("organizations", c, "create_org", None, {"partner_org_id": p, "created_by_user_id": u})
        await s.execute(
            insert(BillingAccountModel).values(organization_id=c)
            .on_conflict_do_nothing(index_elements=["organization_id"])
        )

        # 2. Workflows created by the client, with every JSON column as text.
        wf_rows = await self._rows(
            s,
            f"SELECT id, user_id, folder_id, {', '.join(c_ + '::text AS ' + c_ for c_ in _WF_JSON)} "
            "FROM workflows WHERE organization_id = :p ORDER BY id",
            p=p,
        )
        moving = {w["id"] for w in wf_rows if w["user_id"] == u}
        defs = await self._rows(
            s,
            f"SELECT d.id, d.workflow_id, {', '.join('d.' + c_ + '::text AS ' + c_ for c_ in _DEF_JSON)} "
            "FROM workflow_definitions d JOIN workflows w ON w.id = d.workflow_id "
            "WHERE w.organization_id = :p ORDER BY d.id",
            p=p,
        )
        client_texts = [w[c_] or "" for w in wf_rows if w["id"] in moving for c_ in _WF_JSON]
        client_texts += [d[c_] or "" for d in defs if d["workflow_id"] in moving for c_ in _DEF_JSON]
        partner_texts = [w[c_] or "" for w in wf_rows if w["id"] not in moving for c_ in _WF_JSON]
        partner_texts += [d[c_] or "" for d in defs if d["workflow_id"] not in moving for c_ in _DEF_JSON]

        # 3. Library resources and where each one lives after the move (4.3 library rule).
        res = await self._load_resources(s, p)
        # Another not-yet-migrated client's resources are not partner resources (D16): never copy/move them.
        others = {x["id"] for x in await self._rows(
            s,
            "SELECT u.id FROM users u JOIN organization_users ou ON ou.user_id = u.id AND ou.organization_id = :p "
            "WHERE u.role = 'normal_user' AND NOT u.is_superuser AND u.id <> :u "
            "AND u.id IS DISTINCT FROM :creator",
            p=p, u=u, creator=org[0]["created_by_user_id"],
        )}
        for r in res:
            if r["created_by"] in others:
                r["home"], r["attached"] = "foreign", False
            elif r["kind"] == "recording" and r["workflow_id"] is not None:
                r["home"] = "client" if r["workflow_id"] in moving else "partner"
                r["attached"] = True
            else:
                r["home"] = "client" if r["created_by"] == u else "partner"
                r["attached"] = False
        # A client-created resource that a partner agent or tool also uses stays
        # with the partner (its live agents are untouched); the client gets a copy.
        ptext = "\n".join(partner_texts + [r["text"] for r in res if r["home"] == "partner"])
        changed = True
        while changed:
            changed = False
            for r in res:
                if r["home"] == "client" and not r["attached"] and r["token"] in ptext:
                    r["home"] = "partner"
                    ptext += "\n" + r["text"]
                    changed = True
        # Partner-referenced recordings attached to a moving workflow: move, plus a partner copy.
        to_partner = [r for r in res if r["home"] == "client" and r["attached"] and r["token"] in ptext]
        ctext = "\n".join(client_texts + [r["text"] for r in res if r["home"] == "client"])
        to_client: list[dict] = []
        changed = True
        while changed:
            changed = False
            for r in res:
                if r["home"] == "partner" and r not in to_client and r["token"] in ctext:
                    to_client.append(r)
                    ctext += "\n" + r["text"]
                    changed = True
        foreign = [r for r in res if r["home"] == "foreign" and r["token"] in ctext]
        if foreign:
            raise MigrationSkip("needs_manual", "uses resources created by another client of this partner: "
                                + ", ".join(f"{r['kind']} id {r['id']}" for r in foreign))
        uuid_map = {r["token"]: str(uuid.uuid4()) for r in to_client if r["kind"] != "recording"}

        def rewrite(t: Optional[str]) -> Optional[str]:
            if t is None:
                return t
            for old, new in uuid_map.items():
                t = t.replace(old, new)
            return t

        def rekey_ambient(t: Optional[str]) -> Optional[str]:
            # Custom background-noise files live under ambient-noise/{org}/; follow the workflow.
            try:
                amb = (json.loads(t) or {}).get("ambient_noise_configuration") if t else None
            except (ValueError, AttributeError):
                return t
            if not isinstance(amb, dict):
                return t
            backend, key = amb.get("storage_backend"), amb.get("storage_key")
            if not (new := self._rekey(ctx, backend, key, "ambient-noise")):
                return t
            if ctx.s3.count((backend, key, new)) > 1:  # same file in the workflow and its versions
                ctx.s3.pop()
            return t.replace(json.dumps(key)[1:-1], json.dumps(new)[1:-1])

        # 4. Folders and workflows.
        folder_map: dict[int, int] = {}
        for w in wf_rows:
            if w["id"] not in moving:
                continue
            values: dict[str, Any] = {"organization_id": c}
            if w["folder_id"] is not None:
                if w["folder_id"] not in folder_map:
                    folder_map[w["folder_id"]] = await self._copy_one(
                        s, ctx, "folders", w["folder_id"], {"organization_id": c}, "folder"
                    )
                values["folder_id"] = folder_map[w["folder_id"]]
            for c_ in _WF_JSON:
                new = rewrite(w[c_])
                if c_ == "workflow_configurations":
                    new = rekey_ambient(new)
                if new != w[c_]:
                    values[c_] = new
            await self._move(s, ctx, "workflows", w["id"], values)
        for d in defs:
            if d["workflow_id"] in moving:
                new_vals = {c_: rewrite(d[c_]) for c_ in _DEF_JSON}
                new_vals["workflow_configurations"] = rekey_ambient(new_vals["workflow_configurations"])
                values = {c_: v for c_, v in new_vals.items() if v != d[c_]}
                if values:
                    old = {c_: d[c_] for c_ in values}
                    await self._update(s, "workflow_definitions", "id", d["id"], values)
                    ctx.add("workflow_definitions", d["id"], "rewrite", old, values)

        # 5. Rows hanging off a moving workflow follow it.
        if moving:
            ids = sorted(moving)
            for table in ("agent_triggers", "embed_tokens"):
                for r in await self._rows(
                    s, f"SELECT id FROM {table} WHERE organization_id = :p AND workflow_id = ANY(:w)",
                    p=p, w=ids,
                ):
                    await self._move(s, ctx, table, r["id"], {"organization_id": c})
            for r in await self._rows(
                s,
                "SELECT d.id FROM webhook_deliveries d JOIN workflow_runs r ON r.id = d.workflow_run_id "
                "WHERE d.organization_id = :p AND r.workflow_id = ANY(:w)",
                p=p, w=ids,
            ):
                await self._move(s, ctx, "webhook_deliveries", r["id"], {"organization_id": c})

        # 6. Move client-home resources; copy partner-home ones the client needs.
        for r in res:
            if r["home"] == "client":
                await self._move_resource(s, ctx, r, rewrite)
        for r in to_partner:  # after the move, so (recording_id, org) stays unique
            await self._copy_one(
                s, ctx, "workflow_recordings", r["id"],
                {"organization_id": p, "workflow_id": None}, f"recording {r['token']} (partner copy)",
            )
        for r in to_client:
            await self._copy_resource(s, ctx, r, uuid_map, rewrite)
            if r["kind"] == "credential":
                ctx.notes.append(f"partner credential '{r['name']}' copied into client org (D16)")

        # 7. Campaigns follow their workflow; telephony follows numbers and campaigns.
        campaigns = await self._rows(
            s,
            "SELECT id, telephony_configuration_id, source_id FROM campaigns "
            "WHERE organization_id = :p AND workflow_id = ANY(:w) ORDER BY id",
            p=p, w=sorted(moving),
        )
        cfg_map = await self._move_telephony(s, ctx, moving, campaigns, account_fields, persistent)
        for camp in campaigns:
            values = {"organization_id": c}
            if camp["telephony_configuration_id"] in cfg_map:
                values["telephony_configuration_id"] = cfg_map[camp["telephony_configuration_id"]]
            if new_key := self._rekey(ctx, None, camp["source_id"], "campaigns"):
                values["source_id"] = new_key
            await self._move(s, ctx, "campaigns", camp["id"], values)

        # 8. Things that follow the user.
        for table, col in (("api_keys", "created_by"), ("integrations", "created_by"),
                           ("calendar_connections", "user_id"), ("appointments", "user_id")):
            for r in await self._rows(
                s, f"SELECT id FROM {table} WHERE organization_id = :p AND {col} = :u ORDER BY id", p=p, u=u
            ):
                await self._move(s, ctx, table, r["id"], {"organization_id": c})

        # 9. Org-level model configuration and preferences (D16), platform config.
        for r in await self._rows(
            s,
            "SELECT id, key, value::text AS value FROM organization_configurations "
            "WHERE organization_id = :p AND key = ANY(:k) ORDER BY id",
            p=p, k=list(_COPIED_ORG_CONFIG_KEYS),
        ):
            await self._copy_one(s, ctx, "organization_configurations", r["id"], {"organization_id": c}, r["key"])
            if r["key"] == "MODEL_CONFIGURATION_V2" and re.search(r'"api_key"\s*:\s*"[^"]+', r["value"] or ""):
                ctx.notes.append("model configuration with BYO provider API key copied into client org (D16)")
        for r in await self._rows(s, "SELECT id FROM org_platform_config WHERE organization_id = :p", p=p):
            await self._copy_one(s, ctx, "org_platform_config", r["id"], {"organization_id": c}, "platform config")

        # 10. Membership (step 4).
        await s.execute(
            text("DELETE FROM organization_users WHERE user_id = :u AND organization_id = :p"), {"u": u, "p": p}
        )
        await s.execute(
            text("INSERT INTO organization_users (user_id, organization_id) VALUES (:u, :c)"), {"u": u, "c": c}
        )
        await s.execute(text("UPDATE users SET selected_organization_id = :c WHERE id = :u"), {"u": u, "c": c})
        ctx.add(
            "organization_users", u, "membership",
            {"organization_id": p, "selected_organization_id": user["selected_organization_id"]},
            {"organization_id": c, "selected_organization_id": c},
        )

    async def _load_resources(self, s, p: int) -> list[dict]:
        res = []
        for r in await self._rows(
            s, "SELECT id, tool_uuid, name, created_by, definition::text AS definition "
               "FROM tools WHERE organization_id = :p ORDER BY id", p=p,
        ):
            res.append({"kind": "tool", "id": r["id"], "token": r["tool_uuid"], "name": r["name"],
                        "created_by": r["created_by"], "text": r["definition"] or "", "workflow_id": None})
        for r in await self._rows(
            s, "SELECT id, credential_uuid, name, created_by FROM external_credentials "
               "WHERE organization_id = :p ORDER BY id", p=p,
        ):
            res.append({"kind": "credential", "id": r["id"], "token": r["credential_uuid"], "name": r["name"],
                        "created_by": r["created_by"], "text": "", "workflow_id": None})
        for r in await self._rows(
            s, "SELECT id, document_uuid, filename, created_by, custom_metadata::text AS meta "
               "FROM knowledge_base_documents WHERE organization_id = :p ORDER BY id", p=p,
        ):
            res.append({"kind": "document", "id": r["id"], "token": r["document_uuid"], "name": r["filename"],
                        "created_by": r["created_by"], "text": "", "workflow_id": None, "meta": r["meta"]})
        for r in await self._rows(
            s, "SELECT id, recording_id, workflow_id, created_by, storage_key, storage_backend "
               "FROM workflow_recordings WHERE organization_id = :p ORDER BY id", p=p,
        ):
            # Recording ids are unique per org only, so copies keep the id (no rewrite)
            # and the search token is the quoted JSON string value.
            res.append({"kind": "recording", "id": r["id"], "token": f'"{r["recording_id"]}"',
                        "rid": r["recording_id"], "name": r["recording_id"], "created_by": r["created_by"],
                        "text": "", "workflow_id": r["workflow_id"], "storage_key": r["storage_key"],
                        "backend": r["storage_backend"]})
        return res

    def _kb_meta(self, ctx: _Ctx, meta_text: Optional[str], new_uuid: Optional[str]) -> Optional[str]:
        meta = json.loads(meta_text) if meta_text else {}
        key = meta.get("s3_key") if isinstance(meta, dict) else None
        tail = None
        if key and new_uuid:
            parts = key.split("/", 3)  # knowledge_base/{org}/{uuid}/{filename}
            tail = f"{new_uuid}/{parts[3]}" if len(parts) == 4 else None
        new_key = self._rekey(ctx, None, key, "knowledge_base", tail)
        if not new_key:
            return None
        meta["s3_key"] = new_key
        return json.dumps(meta)

    async def _move_resource(self, s, ctx: _Ctx, r: dict, rewrite) -> None:
        c = ctx.client
        if r["kind"] == "tool":
            values = {"organization_id": c}
            if (new := rewrite(r["text"])) != r["text"]:
                values["definition"] = new
            await self._move(s, ctx, "tools", r["id"], values)
        elif r["kind"] == "credential":
            await self._move(s, ctx, "external_credentials", r["id"], {"organization_id": c})
        elif r["kind"] == "document":
            values = {"organization_id": c}
            if meta := self._kb_meta(ctx, r["meta"], None):
                values["custom_metadata"] = meta
            await self._move(s, ctx, "knowledge_base_documents", r["id"], values)
            await self._move(s, ctx, "knowledge_base_chunks", r["id"], {"organization_id": c})
        else:
            values = {"organization_id": c}
            if key := self._rekey(ctx, r["backend"], r["storage_key"], "recordings"):
                values["storage_key"] = key
            await self._move(s, ctx, "workflow_recordings", r["id"], values)

    async def _copy_resource(self, s, ctx: _Ctx, r: dict, uuid_map: dict, rewrite) -> None:
        c = ctx.client
        if r["kind"] == "tool":
            await self._copy_one(s, ctx, "tools", r["id"], {
                "organization_id": c, "tool_uuid": uuid_map[r["token"]], "definition": rewrite(r["text"]),
            }, f"tool '{r['name']}'")
        elif r["kind"] == "credential":
            await self._copy_one(s, ctx, "external_credentials", r["id"], {
                "organization_id": c, "credential_uuid": uuid_map[r["token"]],
            }, f"credential '{r['name']}'")
        elif r["kind"] == "document":
            new_uuid = uuid_map[r["token"]]
            overrides = {"organization_id": c, "document_uuid": new_uuid}
            if meta := self._kb_meta(ctx, r["meta"], new_uuid):
                overrides["custom_metadata"] = meta
            new_id = await self._copy_one(s, ctx, "knowledge_base_documents", r["id"], overrides,
                                          f"document '{r['name']}'")
            # Chunks are deleted with their document (FK cascade), so they are not logged.
            await self._copy(s, "knowledge_base_chunks", "document_id = :d", {"d": r["id"]},
                             {"document_id": new_id, "organization_id": c})
        else:
            overrides = {"organization_id": c, "workflow_id": None}
            if key := self._rekey(ctx, r["backend"], r["storage_key"], "recordings"):
                overrides["storage_key"] = key
            await self._copy_one(s, ctx, "workflow_recordings", r["id"], overrides, f"recording {r['rid']}")

    async def _move_telephony(self, s, ctx: _Ctx, moving: set, campaigns: list, account_fields, persistent) -> dict:
        """Move or clone configs so every moved number and campaign shares the client org.

        Returns {old config id: client config id} for re-pointing campaigns.
        """
        p, c = ctx.partner, ctx.client
        routed = await self._rows(
            s,
            "SELECT id, telephony_configuration_id AS cfg, telephony_trunk_id AS trunk, address "
            "FROM telephony_phone_numbers WHERE organization_id = :p AND inbound_workflow_id = ANY(:w) "
            "ORDER BY id",
            p=p, w=sorted(moving),
        )
        cfg_ids = {n["cfg"] for n in routed} | {
            k["telephony_configuration_id"] for k in campaigns if k["telephony_configuration_id"]
        }
        moving_campaigns = {k["id"] for k in campaigns}
        cfg_map: dict[int, int] = {}
        moved_numbers: list[int] = []
        for cfg_id in sorted(cfg_ids):
            cfg = (await self._rows(
                s, "SELECT id, name, provider, organization_id, is_default_outbound "
                   "FROM telephony_configurations WHERE id = :i", i=cfg_id,
            ))[0]
            if cfg["organization_id"] != p:
                raise MigrationSkip("needs_manual", f"campaign uses telephony config {cfg_id} of another org")
            nums = await self._rows(
                s, "SELECT id, inbound_workflow_id FROM telephony_phone_numbers "
                   "WHERE telephony_configuration_id = :i", i=cfg_id,
            )
            users_ = await self._rows(
                s, "SELECT id FROM campaigns WHERE telephony_configuration_id = :i", i=cfg_id,
            )
            whole = (
                all(n["inbound_workflow_id"] in moving for n in nums)
                and all(k["id"] in moving_campaigns for k in users_)
                and not cfg["is_default_outbound"]  # the partner's default outbound path stays
            )
            mine = [n for n in routed if n["cfg"] == cfg_id]
            if whole:
                await self._move(s, ctx, "telephony_configurations", cfg_id, {"organization_id": c})
                for n in nums:
                    await self._move(s, ctx, "telephony_phone_numbers", n["id"], {"organization_id": c})
                moved_numbers += [n["id"] for n in nums]
                ctx.notes.append(f"telephony config '{cfg['name']}' ({cfg['provider']}) moved whole")
                continue
            if cfg["provider"] in persistent:
                raise MigrationSkip(
                    "needs_manual",
                    f"{cfg['provider']} config '{cfg['name']}' is shared with the partner and is never "
                    "cloned (persistent connection); move its numbers/campaigns manually",
                )
            has_default = await self._rows(
                s, "SELECT 1 FROM telephony_configurations WHERE organization_id = :c AND is_default_outbound",
                c=c,
            )
            new_cfg = await self._copy_one(s, ctx, "telephony_configurations", cfg_id, {
                "organization_id": c, "is_default_outbound": bool(cfg["is_default_outbound"] and not has_default),
            }, f"telephony config '{cfg['name']}' ({cfg['provider']}) clone")
            ctx.notes.append(
                f"telephony config '{cfg['name']}' ({cfg['provider']}) cloned: partner carrier "
                "credentials now also in the client org"
            )
            trunk_map = {}
            for t in await self._rows(
                s, "SELECT id FROM telephony_trunks WHERE telephony_configuration_id = :i ORDER BY id", i=cfg_id
            ):
                trunk_map[t["id"]] = await self._copy_one(
                    s, ctx, "telephony_trunks", t["id"], {"telephony_configuration_id": new_cfg}, "trunk"
                )
            for n in mine:
                await self._move(s, ctx, "telephony_phone_numbers", n["id"], {
                    "organization_id": c, "telephony_configuration_id": new_cfg,
                    "telephony_trunk_id": trunk_map.get(n["trunk"]),
                })
                moved_numbers.append(n["id"])
            cfg_map[cfg_id] = new_cfg
        for nid in moved_numbers:
            ctx.notes.append(f"phone number {nid} moved to client org")
        await self._assert_routing_unique(s, moved_numbers, account_fields)
        return cfg_map

    async def _assert_routing_unique(self, s, number_ids: list[int], account_fields: dict[str, str]) -> None:
        """In-transaction twin of find_inbound_routing_conflicts for the moved numbers."""
        for nid in number_ids:
            n = (await self._rows(
                s,
                "SELECT n.address_normalized, t.provider, t.credentials::text AS creds "
                "FROM telephony_phone_numbers n JOIN telephony_configurations t "
                "ON t.id = n.telephony_configuration_id WHERE n.id = :i",
                i=nid,
            ))[0]
            field = account_fields.get(n["provider"])
            account = (json.loads(n["creds"] or "{}") or {}).get(field) if field else None
            if not account:
                continue
            hits = await self._rows(
                s,
                "SELECT n.id FROM telephony_phone_numbers n JOIN telephony_configurations t "
                "ON t.id = n.telephony_configuration_id WHERE t.provider = :prov "
                "AND t.credentials ->> :f = :a AND n.address_normalized = :addr AND n.id <> :i",
                prov=n["provider"], f=field, a=account, addr=n["address_normalized"], i=nid,
            )
            if hits:
                raise MigrationSkip("needs_manual", f"inbound routing conflict for number {nid}")

    async def _write_log(self, s, ctx: _Ctx) -> None:
        if not ctx.log:
            return
        await s.execute(
            text(
                "INSERT INTO org_migration_log (batch_id, partner_org_id, client_user_id, client_org_id, "
                "table_name, row_pk, action, old_value, new_value, created_at) VALUES (CAST(:b AS UUID), "
                ":p, :u, :c, :table_name, :row_pk, :action, CAST(CAST(:old AS TEXT) AS JSONB), "
                "CAST(CAST(:new AS TEXT) AS JSONB), now())"
            ),
            [
                {"b": str(ctx.batch_id), "p": ctx.partner, "u": ctx.user, "c": ctx.client,
                 "table_name": e["table_name"], "row_pk": e["row_pk"], "action": e["action"],
                 "old": json.dumps(e["old_value"]), "new": json.dumps(e["new_value"])}
                for e in ctx.log
            ],
        )

    # --------------------------------------------------------------- rollback
    async def list_migration_batch_clients(self, batch_id: uuid.UUID, client_org_id: Optional[int] = None) -> list[int]:
        async with self.async_session() as s:
            rows = await self._rows(
                s,
                "SELECT DISTINCT client_org_id FROM org_migration_log WHERE batch_id = CAST(:b AS UUID) "
                "AND rolled_back_at IS NULL AND (CAST(:c AS INTEGER) IS NULL OR client_org_id = :c) "
                "ORDER BY client_org_id",
                b=str(batch_id), c=client_org_id,
            )
        return [r["client_org_id"] for r in rows]

    async def rollback_partner_client(self, batch_id: uuid.UUID, client_org_id: int) -> dict:
        """Replay one client's log in reverse, in one transaction (4.4). Refuses rather than guesses."""
        async with self.async_session() as s:
            async with s.begin():
                log = await self._rows(
                    s,
                    "SELECT id, table_name, row_pk, action, old_value, client_user_id, partner_org_id "
                    "FROM org_migration_log WHERE batch_id = CAST(:b AS UUID) AND client_org_id = :c "
                    "AND rolled_back_at IS NULL ORDER BY id DESC",
                    b=str(batch_id), c=client_org_id,
                )
                if not log:
                    return {"client_org_id": client_org_id, "status": "nothing_to_roll_back"}
                org = await self._rows(
                    s, "SELECT id FROM organizations WHERE id = :c FOR UPDATE", c=client_org_id
                )
                if not org:
                    return {"client_org_id": client_org_id, "status": "refused", "reason": "client org missing"}
                problems = await self._rollback_blockers(s, client_org_id, log)
                if problems:
                    return {"client_org_id": client_org_id, "status": "refused", "reasons": problems}
                await _allow_ledger_purge(s)
                for e in log:
                    t, pk, old = e["table_name"], e["row_pk"], e["old_value"] or {}
                    if e["action"] in ("move", "rewrite"):
                        key = _LOG_KEY.get(t, "id")
                        await self._update(s, t, key, int(pk), old)
                    elif e["action"] == "copy":
                        await s.execute(text(f"DELETE FROM {t} WHERE id = :i"), {"i": int(pk)})
                    elif e["action"] == "membership":
                        u = int(pk)
                        await s.execute(text(
                            "DELETE FROM organization_users WHERE user_id = :u AND organization_id = :c"
                        ), {"u": u, "c": client_org_id})
                        await s.execute(text(
                            "INSERT INTO organization_users (user_id, organization_id) VALUES (:u, :p) "
                            "ON CONFLICT DO NOTHING"
                        ), {"u": u, "p": old["organization_id"]})
                        await s.execute(text(
                            "UPDATE users SET selected_organization_id = :o WHERE id = :u"
                        ), {"u": u, "o": old["selected_organization_id"]})
                    elif e["action"] == "create_org":
                        for table in ("ledger_entries", "ledger_transactions", "ledger_grants",
                                      "trial_grants", "billing_accounts", "organization_configurations"):
                            await s.execute(
                                text(f"DELETE FROM {table} WHERE organization_id = :c"), {"c": client_org_id}
                            )
                        await s.execute(text("DELETE FROM organizations WHERE id = :c"), {"c": client_org_id})
                await s.execute(text(
                    "UPDATE org_migration_log SET rolled_back_at = now() WHERE batch_id = CAST(:b AS UUID) "
                    "AND client_org_id = :c AND rolled_back_at IS NULL"
                ), {"b": str(batch_id), "c": client_org_id})
        return {"client_org_id": client_org_id, "status": "rolled_back", "rows": len(log)}

    async def _rollback_blockers(self, s, c: int, log: list[dict]) -> list[str]:
        problems = []
        checks = {
            "succeeded payment": "SELECT count(*) FROM payments WHERE organization_id = :c AND status = 'succeeded'",
            "non-trial ledger grant": "SELECT count(*) FROM ledger_grants WHERE organization_id = :c AND source <> 'trial'",
            "non-grant ledger transaction (usage)": "SELECT count(*) FROM ledger_transactions WHERE organization_id = :c AND kind <> 'grant'",
            "usage reservation": "SELECT count(*) FROM usage_reservations WHERE organization_id = :c",
            "member other than the client": "SELECT count(*) FROM organization_users ou WHERE organization_id = :c "
                                            "AND user_id NOT IN (SELECT client_user_id FROM org_migration_log "
                                            "WHERE client_org_id = :c AND client_user_id IS NOT NULL)",
            "client org linked as partner of another org": "SELECT count(*) FROM organizations WHERE partner_org_id = :c",
        }
        for label, sql in checks.items():
            if (await s.execute(text(sql), {"c": c})).scalar_one():
                problems.append(label)
        known = {(e["table_name"], e["row_pk"]) for e in log if e["action"] in ("move", "copy", "rewrite")}
        skip = {"organization_users", "billing_accounts", "trial_grants", "ledger_grants", "ledger_transactions",
                "ledger_entries", "usage_reservations", "payments", "admin_audit_log",
                "outbox_events"}  # event log, pruned after 7 days; not client data
        tables = await self._rows(
            s,
            "SELECT c.table_name, bool_or(i.column_name IS NOT NULL) AS has_id "
            "FROM information_schema.columns c LEFT JOIN information_schema.columns i "
            "ON i.table_schema = c.table_schema AND i.table_name = c.table_name AND i.column_name = 'id' "
            "WHERE c.table_schema = current_schema() AND c.column_name = 'organization_id' "
            "GROUP BY c.table_name ORDER BY c.table_name",
        )
        for t in tables:
            name = t["table_name"]
            if name in skip:
                continue
            if name == "knowledge_base_chunks":
                rows = await self._rows(s, "SELECT DISTINCT document_id AS id FROM knowledge_base_chunks "
                                           "WHERE organization_id = :c", c=c)
                unknown = [r["id"] for r in rows
                           if ("knowledge_base_documents", str(r["id"])) not in known
                           and ("knowledge_base_chunks", str(r["id"])) not in known]
            elif not t["has_id"]:
                n = (await s.execute(text(f"SELECT count(*) FROM {name} WHERE organization_id = :c"), {"c": c})).scalar_one()
                unknown = [f"{n} row(s)"] if n else []
            else:
                extra = " AND key <> 'ORGANIZATION_BOOTSTRAP'" if name == "organization_configurations" else ""
                rows = await self._rows(s, f"SELECT id FROM {name} WHERE organization_id = :c{extra}", c=c)
                unknown = [r["id"] for r in rows if (name, str(r["id"])) not in known]
            if unknown:
                problems.append(f"rows created after the migration in {name}: {unknown[:10]}")
        return problems

    # ----------------------------------------------------------------- verify
    async def verify_partner_migration(
        self, account_fields: dict[str, str], partner_org_id: Optional[int] = None
    ) -> list[str]:
        """Acceptance checks of design 4.5 over partner orgs (one, or all) and their clients.
        Returns human-readable problems (empty = pass)."""
        problems: list[str] = []
        async with self.async_session() as s:
            q = lambda sql, **kw: self._rows(s, sql, **kw)  # noqa: E731
            partners = [r["id"] for r in await q(
                "SELECT id FROM organizations WHERE org_type = 'partner' "
                "AND (CAST(:p AS INTEGER) IS NULL OR id = :p)", p=partner_org_id,
            )]
            scope = partners + [r["id"] for r in await q(
                "SELECT id FROM organizations WHERE partner_org_id = ANY(:ps)", ps=partners,
            )]
            for r in await q(
                "SELECT ou.user_id, ou.organization_id FROM organization_users ou "
                "JOIN users u ON u.id = ou.user_id JOIN organizations o ON o.id = ou.organization_id "
                "WHERE o.id = ANY(:ps) AND u.role = 'normal_user' "
                "AND coalesce(u.is_superuser, false) = false "
                "AND (o.created_by_user_id IS NULL OR o.created_by_user_id <> u.id)", ps=partners,
            ):
                problems.append(f"normal user {r['user_id']} is still a member of partner org {r['organization_id']}")
            for r in await q(
                "SELECT o.id, o.created_by_user_id, array_agg(ou.user_id) AS members FROM organizations o "
                "LEFT JOIN organization_users ou ON ou.organization_id = o.id "
                "WHERE o.partner_org_id = ANY(:ps) GROUP BY o.id", ps=partners,
            ):
                if [m for m in r["members"] if m is not None] != [r["created_by_user_id"]]:
                    problems.append(f"client org {r['id']} members {r['members']} != creator {r['created_by_user_id']}")
            cross = {
                "phone number routes to a workflow in another org": (
                    "SELECT n.id FROM telephony_phone_numbers n JOIN workflows w ON w.id = n.inbound_workflow_id "
                    "WHERE w.organization_id <> n.organization_id", "n", "w"),
                "phone number on a config of another org": (
                    "SELECT n.id FROM telephony_phone_numbers n JOIN telephony_configurations t "
                    "ON t.id = n.telephony_configuration_id WHERE t.organization_id <> n.organization_id", "n", "t"),
                "campaign workflow in another org": (
                    "SELECT k.id FROM campaigns k JOIN workflows w ON w.id = k.workflow_id "
                    "WHERE w.organization_id <> k.organization_id", "k", "w"),
                "campaign telephony config in another org": (
                    "SELECT k.id FROM campaigns k JOIN telephony_configurations t "
                    "ON t.id = k.telephony_configuration_id WHERE t.organization_id <> k.organization_id", "k", "t"),
                "embed token workflow in another org": (
                    "SELECT e.id FROM embed_tokens e JOIN workflows w ON w.id = e.workflow_id "
                    "WHERE w.organization_id <> e.organization_id", "e", "w"),
                "trigger workflow in another org": (
                    "SELECT e.id FROM agent_triggers e JOIN workflows w ON w.id = e.workflow_id "
                    "WHERE w.organization_id <> e.organization_id", "e", "w"),
                "recording workflow in another org": (
                    "SELECT e.id FROM workflow_recordings e JOIN workflows w ON w.id = e.workflow_id "
                    "WHERE w.organization_id <> e.organization_id", "e", "w"),
                "webhook delivery run in another org": (
                    "SELECT d.id FROM webhook_deliveries d JOIN workflow_runs r ON r.id = d.workflow_run_id "
                    "JOIN workflows w ON w.id = r.workflow_id WHERE w.organization_id <> d.organization_id", "d", "w"),
                "KB chunk org differs from its document": (
                    "SELECT DISTINCT k.document_id AS id FROM knowledge_base_chunks k "
                    "JOIN knowledge_base_documents d ON d.id = k.document_id "
                    "WHERE d.organization_id <> k.organization_id", "k", "d"),
            }
            for label, (sql, a, b) in cross.items():
                ids = [r["id"] for r in await q(
                    f"{sql} AND ({a}.organization_id = ANY(:sc) OR {b}.organization_id = ANY(:sc))", sc=scope
                )]
                if ids:
                    problems.append(f"{label}: {ids[:20]}")
            problems += await self._verify_definition_refs(s, scope)
            for provider, field in sorted(account_fields.items()):
                for r in await q(
                    "SELECT n.address_normalized, array_agg(n.id) AS ids FROM telephony_phone_numbers n "
                    "JOIN telephony_configurations t ON t.id = n.telephony_configuration_id "
                    "WHERE t.provider = :prov AND coalesce(t.credentials ->> :f, '') <> '' "
                    "GROUP BY t.credentials ->> :f, n.address_normalized HAVING count(*) > 1",
                    prov=provider, f=field,
                ):
                    problems.append(f"inbound routing conflict ({provider}) {r['address_normalized']}: {r['ids']}")
        return problems

    async def _verify_definition_refs(self, s, scope_ids: list[int]) -> list[str]:
        """No definition or tool in scope references a tool/document/credential/recording of
        another org in scope."""
        scope = "(" + ",".join(str(int(i)) for i in scope_ids or [0]) + ")"
        owner: dict[str, set] = {}
        for sql in (
            f"SELECT tool_uuid AS k, organization_id AS o FROM tools WHERE organization_id IN {scope}",
            f"SELECT document_uuid AS k, organization_id AS o FROM knowledge_base_documents WHERE organization_id IN {scope}",
            f"SELECT credential_uuid AS k, organization_id AS o FROM external_credentials WHERE organization_id IN {scope}",
            f"SELECT recording_id AS k, organization_id AS o FROM workflow_recordings WHERE organization_id IN {scope}",
        ):
            for r in await self._rows(s, sql):
                owner.setdefault(r["k"], set()).add(r["o"])
        texts = await self._rows(
            s,
            f"SELECT 'workflow ' || w.id AS what, w.organization_id AS o, "
            f"concat_ws(' ', {', '.join('w.' + c + '::text' for c in _WF_JSON)}) AS t "
            f"FROM workflows w WHERE w.organization_id IN {scope} "
            f"UNION ALL SELECT 'definition ' || d.id, w.organization_id, "
            f"concat_ws(' ', {', '.join('d.' + c + '::text' for c in _DEF_JSON)}) "
            f"FROM workflow_definitions d JOIN workflows w ON w.id = d.workflow_id "
            f"WHERE w.organization_id IN {scope} "
            f"UNION ALL SELECT 'tool ' || id, organization_id, definition::text FROM tools "
            f"WHERE organization_id IN {scope}",
        )
        problems = []
        for r in texts:
            t = r["t"] or ""
            tokens = set(_UUID_RE.findall(t)) | set(_QUOTED_TOKEN_RE.findall(t))
            bad = sorted(k for k in tokens if k in owner and r["o"] not in owner[k])
            if bad:
                problems.append(f"{r['what']} (org {r['o']}) references another org's resource: {bad[:5]}")
        return problems
