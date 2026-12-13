"""Partner slice 6: moving legacy partner clients into their own orgs (design section 4)."""

import json
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import insert, text

from api.db.db_client import DBClient
from api.db.models import (
    CampaignModel,
    ExternalCredentialModel,
    FolderModel,
    KnowledgeBaseChunkModel,
    KnowledgeBaseDocumentModel,
    OrganizationModel,
    TelephonyConfigurationModel,
    TelephonyPhoneNumberModel,
    ToolModel,
    UserModel,
    WorkflowDefinitionModel,
    WorkflowModel,
    WorkflowRecordingModel,
    organization_users_association,
)
from api.db.platform_client import PlatformClient
from api.services.billing import trial
from api.services.partners import client_migration as cm

PARTNER_TABLES = (
    "workflows", "tools", "external_credentials", "knowledge_base_documents", "knowledge_base_chunks",
    "workflow_recordings", "folders", "telephony_configurations", "telephony_phone_numbers", "campaigns",
    "organization_configurations",
)


@pytest.fixture
async def db(test_engine, monkeypatch):
    client, plat = DBClient(), PlatformClient()
    monkeypatch.setattr(cm, "db_client", client)
    monkeypatch.setattr(trial, "db_client", client)
    monkeypatch.setattr(trial, "platform_client", plat)
    monkeypatch.setattr(cm.constants, "AUTH_PROVIDER", "local")
    await plat.upsert_platform_config(
        trial.TRIAL_KEY,
        {"enabled": True, "days": 14, "minutes": 30, "max_per_ip_per_day": 100, "blocked_email_domains": []},
    )
    yield client
    await client.engine.dispose()
    await plat.engine.dispose()


def _wf_json(*, tools=(), docs=(), recording=None, credential=None):
    data = {"name": "Agent", "prompt": "hi", "tool_uuids": list(tools), "document_uuids": list(docs)}
    if recording:
        data["greeting_recording_id"] = recording
    if credential:
        data["pre_call_fetch_credential_uuid"] = credential
    return {"nodes": [{"id": "1", "type": "startCall", "data": data}], "edges": []}


async def _fixture(db) -> dict:
    """Partner with 2 clients sharing a tool, a KB doc, a telephony config and a folder."""
    tag = uuid.uuid4().hex[:10]
    async with db.async_session() as s:
        admin = UserModel(provider_id=f"oss_admin_{tag}", role="partner_admin", email=f"admin{tag}@example.com")
        a = UserModel(provider_id=f"oss_a_{tag}", role="normal_user", email=f"a{tag}@example.com")
        b = UserModel(provider_id=f"oss_b_{tag}", role="normal_user", email=f"b{tag}@example.com")
        s.add_all([admin, a, b])
        await s.flush()
        partner = OrganizationModel(provider_id=f"org_p_{tag}", org_type="partner", created_by_user_id=admin.id)
        s.add(partner)
        await s.flush()
        p = partner.id
        for u in (admin, a, b):
            await s.execute(insert(organization_users_association).values(user_id=u.id, organization_id=p))
            u.selected_organization_id = p
        folder = FolderModel(organization_id=p, name="Clients")
        tool = ToolModel(organization_id=p, name="Lookup", created_by=admin.id, definition={"type": "http"})
        cred_a = ExternalCredentialModel(organization_id=p, name=f"A key {tag}", created_by=a.id,
                                         credential_data={"token": "s3cret"})
        doc = KnowledgeBaseDocumentModel(organization_id=p, filename="faq.pdf", created_by=admin.id,
                                         custom_metadata={})
        s.add_all([folder, tool, cred_a, doc])
        await s.flush()
        doc.custom_metadata = {"s3_key": f"knowledge_base/{p}/{doc.document_uuid}/faq.pdf"}
        s.add(KnowledgeBaseChunkModel(document_id=doc.id, organization_id=p, chunk_text="x", chunk_index=0,
                                          embedding_model="test", embedding_dimension=1536))
        rec = WorkflowRecordingModel(recording_id=f"r{tag[:7]}", organization_id=p, transcript="hello",
                                     storage_key=f"recordings/{p}/r{tag[:7]}/hello.wav", created_by=admin.id)
        s.add(rec)
        wa = WorkflowModel(name="A agent", user_id=a.id, organization_id=p, folder_id=None,
                           workflow_definition=_wf_json(tools=[tool.tool_uuid], docs=[doc.document_uuid],
                                                        recording=rec.recording_id,
                                                        credential=cred_a.credential_uuid))
        wb = WorkflowModel(name="B agent", user_id=b.id, organization_id=p,
                           workflow_definition=_wf_json(tools=[tool.tool_uuid], docs=[doc.document_uuid]))
        wp = WorkflowModel(name="Partner agent", user_id=admin.id, organization_id=p,
                           workflow_definition=_wf_json(tools=[tool.tool_uuid]))
        s.add_all([wa, wb, wp])
        await s.flush()
        wa.folder_id = wb.folder_id = folder.id
        for w in (wa, wb, wp):
            s.add(WorkflowDefinitionModel(workflow_id=w.id, workflow_json=w.workflow_definition, is_current=True))
        cfg = TelephonyConfigurationModel(organization_id=p, name="Main", provider="twilio",
                                          credentials={"account_sid": f"AC{tag}", "auth_token": "t"})
        s.add(cfg)
        await s.flush()
        nums = []
        for i, w in enumerate((wa, wb)):
            addr = f"+4420{int(tag[:6], 16) % 10**7:07d}{i}"
            n = TelephonyPhoneNumberModel(organization_id=p, telephony_configuration_id=cfg.id, address=addr,
                                          address_normalized=addr, address_type="pstn", inbound_workflow_id=w.id)
            s.add(n)
            nums.append(n)
        camp = CampaignModel(name="A calls", organization_id=p, workflow_id=wa.id, created_by=a.id,
                             telephony_configuration_id=cfg.id, source_id=f"campaigns/{p}/x_leads.csv",
                             state="paused")
        s.add(camp)
        await s.flush()
        out = {"p": p, "admin": admin.id, "a": a.id, "b": b.id, "wa": wa.id, "wb": wb.id, "wp": wp.id,
               "tool": tool.id, "tool_uuid": tool.tool_uuid, "doc": doc.id, "cred_a": cred_a.id, "cfg": cfg.id,
               "rec": rec.id, "camp": camp.id, "nums": [n.id for n in nums], "folder": folder.id}
        await s.commit()
    return out


async def _snapshot(db, f) -> dict:
    """Every row the migration can touch, as Postgres renders it (byte level)."""
    snap = {}
    async with db.async_session() as s:
        for t in PARTNER_TABLES:
            snap[t] = (await s.execute(text(
                f"SELECT row_to_json(t)::text FROM {t} t WHERE organization_id = :p ORDER BY id"
            ), {"p": f["p"]})).scalars().all()
        ids = [f["a"], f["b"], f["admin"]]
        snap["workflow_definitions"] = (await s.execute(text(
            "SELECT row_to_json(d)::text FROM workflow_definitions d WHERE workflow_id = ANY(:w) ORDER BY id"
        ), {"w": [f["wa"], f["wb"], f["wp"]]})).scalars().all()
        snap["users"] = (await s.execute(text(
            "SELECT row_to_json(u)::text FROM users u WHERE id = ANY(:i) ORDER BY id"), {"i": ids})).scalars().all()
        snap["organization_users"] = (await s.execute(text(
            "SELECT row_to_json(m)::text FROM organization_users m WHERE user_id = ANY(:i) "
            "ORDER BY user_id, organization_id"), {"i": ids})).scalars().all()
        snap["client_orgs"] = (await s.execute(text(
            "SELECT id FROM organizations WHERE partner_org_id = :p"), {"p": f["p"]})).scalars().all()
    return snap


async def _scalar(db, sql, **kw):
    async with db.async_session() as s:
        return (await s.execute(text(sql), kw)).scalar()


async def test_dry_run_changes_nothing(db):
    f = await _fixture(db)
    before = await _snapshot(db, f)
    copier = AsyncMock(return_value=True)
    report = await cm.migrate(execute=False, partner_org_id=f["p"], copy_object=copier)
    assert await _snapshot(db, f) == before
    copier.assert_not_called()
    clients = report["partners"][0]["clients"]
    assert [c["status"] for c in clients] == ["dry_run", "dry_run"]
    a_rep = clients[0]
    assert a_rep["counts"]["move:workflows"] == 1
    assert {c["what"].split()[0] for c in a_rep["copies"]} >= {"tool", "document", "recording", "folder"}
    assert any("cloned" in n for n in a_rep["notes"])
    assert {x["to"].split("/")[0] for x in a_rep["s3_copies"]} == {"knowledge_base", "recordings", "campaigns"}
    assert await _scalar(db, "SELECT count(*) FROM org_migration_log WHERE batch_id = CAST(:b AS UUID)",
                         b=report["batch_id"]) == 0


async def test_execute_verify_rerun_and_rollback(db):
    f = await _fixture(db)
    before = await _snapshot(db, f)
    copier = AsyncMock(return_value=True)
    report = await cm.migrate(execute=True, partner_org_id=f["p"], copy_object=copier)
    clients = report["partners"][0]["clients"]
    assert [c["status"] for c in clients] == ["migrated", "migrated"]
    assert all(c["trial"]["granted"] for c in clients)
    assert await cm.verify(f["p"]) == []

    org_a, org_b = clients[0]["client_org_id"], clients[1]["client_org_id"]
    assert await _scalar(db, "SELECT organization_id FROM workflows WHERE id = :i", i=f["wa"]) == org_a
    assert await _scalar(db, "SELECT organization_id FROM workflows WHERE id = :i", i=f["wp"]) == f["p"]
    # Shared partner tool stays; each client got its own copy, referenced by a new uuid.
    assert await _scalar(db, "SELECT organization_id FROM tools WHERE id = :i", i=f["tool"]) == f["p"]
    wa_json = await _scalar(db, "SELECT workflow_definition::text FROM workflows WHERE id = :i", i=f["wa"])
    assert f["tool_uuid"] not in wa_json
    assert await _scalar(db, "SELECT count(*) FROM tools WHERE organization_id = :o", o=org_a) == 1
    # Client-created credential moved; KB chunk copied with its doc; recording copied under the new prefix.
    assert await _scalar(db, "SELECT organization_id FROM external_credentials WHERE id = :i",
                         i=f["cred_a"]) == org_a
    assert await _scalar(db, "SELECT count(*) FROM knowledge_base_chunks WHERE organization_id = :o", o=org_a) == 1
    key = await _scalar(db, "SELECT storage_key FROM workflow_recordings WHERE organization_id = :o", o=org_a)
    assert key.startswith(f"recordings/{org_a}/")
    # Shared twilio config cloned per client; each number moved to its client's clone.
    for num, org in zip(f["nums"], (org_a, org_b)):
        assert await _scalar(db, "SELECT t.organization_id FROM telephony_phone_numbers n JOIN "
                             "telephony_configurations t ON t.id = n.telephony_configuration_id "
                             "WHERE n.id = :i", i=num) == org
    camp = await _scalar(db, "SELECT source_id FROM campaigns WHERE id = :i", i=f["camp"])
    assert camp.startswith(f"campaigns/{org_a}/")
    assert await _scalar(db, "SELECT name FROM folders WHERE organization_id = :o", o=org_b) == "Clients"
    assert await _scalar(db, "SELECT created_by_user_id FROM organizations WHERE id = :o", o=org_a) == f["a"]
    assert await _scalar(db, "SELECT selected_organization_id FROM users WHERE id = :i", i=f["b"]) == org_b
    copied = {c.args[1] for c in copier.call_args_list}
    assert f"campaigns/{f['p']}/x_leads.csv" in copied

    # Second execute is a no-op.
    again = await cm.migrate(execute=True, partner_org_id=f["p"], copy_object=copier)
    assert again["partners"][0]["clients"] == []

    # Rollback restores every touched row byte for byte and removes the client orgs.
    result = await cm.rollback(uuid.UUID(report["batch_id"]))
    assert [r["status"] for r in result] == ["rolled_back", "rolled_back"], result
    assert await _snapshot(db, f) == before
    assert await _scalar(db, "SELECT count(*) FROM organizations WHERE id = ANY(:o)", o=[org_a, org_b]) == 0


async def test_rollback_refused_after_new_rows(db):
    f = await _fixture(db)
    report = await cm.migrate(execute=True, partner_org_id=f["p"], no_trial=True,
                              copy_object=AsyncMock(return_value=True))
    org_a = report["partners"][0]["clients"][0]["client_org_id"]
    async with db.async_session() as s:
        s.add(FolderModel(organization_id=org_a, name="made later"))
        await s.commit()
    res = await cm.rollback(uuid.UUID(report["batch_id"]), org_a)
    assert res[0]["status"] == "refused" and "folders" in str(res[0]["reasons"])


async def test_refuses_with_running_campaign(db):
    f = await _fixture(db)
    async with db.async_session() as s:
        await s.execute(text("UPDATE campaigns SET state = 'running' WHERE id = :i"), {"i": f["camp"]})
        await s.commit()
    before = await _snapshot(db, f)
    report = await cm.migrate(execute=True, partner_org_id=f["p"], copy_object=AsyncMock())
    part = report["partners"][0]
    assert part["status"] == "refused" and part["blockers"] == {"running_campaigns": 1}
    assert await _snapshot(db, f) == before


async def test_stack_user_reported_not_moved(db):
    f = await _fixture(db)
    async with db.async_session() as s:
        await s.execute(text("UPDATE users SET provider_id = :x WHERE id = :i"),
                        {"x": str(uuid.uuid4()), "i": f["b"]})
        await s.commit()
    report = await cm.migrate(execute=True, partner_org_id=f["p"], copy_object=AsyncMock(return_value=True))
    by_user = {c["user_id"]: c for c in report["partners"][0]["clients"]}
    assert by_user[f["a"]]["status"] == "migrated"
    assert by_user[f["b"]]["status"] == "needs_manual" and "Stack" in by_user[f["b"]]["reason"]
    assert await _scalar(db, "SELECT organization_id FROM workflows WHERE id = :i", i=f["wb"]) == f["p"]
    # B's number still routes to B's (unmoved) agent on the partner's original config.
    assert await _scalar(db, "SELECT organization_id FROM telephony_phone_numbers WHERE id = :i",
                         i=f["nums"][1]) == f["p"]


async def test_other_clients_credential_is_never_copied(db):
    f = await _fixture(db)
    async with db.async_session() as s:
        cred_b = ExternalCredentialModel(organization_id=f["p"], name="B key", created_by=f["b"],
                                         credential_data={"token": "b-secret"})
        cred_b2 = ExternalCredentialModel(organization_id=f["p"], name="B own", created_by=f["b"],
                                          credential_data={"token": "b2"})
        s.add_all([cred_b, cred_b2])
        await s.flush()
        wa = await s.get(WorkflowModel, f["wa"])
        wa.workflow_definition = _wf_json(credential=cred_b.credential_uuid)
        wb = await s.get(WorkflowModel, f["wb"])
        wb.workflow_definition = _wf_json(credential=cred_b2.credential_uuid)
        f["cred_b"], f["cred_b2"] = cred_b.id, cred_b2.id
        await s.commit()
    report = await cm.migrate(execute=True, partner_org_id=f["p"], copy_object=AsyncMock(return_value=True))
    by_user = {c["user_id"]: c for c in report["partners"][0]["clients"]}
    a_rep = by_user[f["a"]]
    assert a_rep["status"] == "needs_manual"
    assert f"credential id {f['cred_b']}" in a_rep["reason"] and "b-secret" not in a_rep["reason"]
    assert await _scalar(db, "SELECT organization_id FROM workflows WHERE id = :i", i=f["wa"]) == f["p"]
    assert await _scalar(db, "SELECT count(*) FROM organizations WHERE created_by_user_id = :u "
                         "AND partner_org_id IS NOT NULL", u=f["a"]) == 0
    assert by_user[f["b"]]["status"] == "migrated"
    org_b = by_user[f["b"]]["client_org_id"]
    assert await _scalar(db, "SELECT organization_id FROM external_credentials WHERE id = :i",
                         i=f["cred_b2"]) == org_b
    # B's credential still used by A's (unmigrated) agent stays put; no copy of it exists anywhere else.
    assert await _scalar(db, "SELECT count(*) FROM external_credentials WHERE name = 'B key'") == 1
    assert await _scalar(db, "SELECT organization_id FROM external_credentials WHERE id = :i",
                         i=f["cred_b"]) == f["p"]
    assert await _scalar(db, "SELECT organization_id FROM external_credentials WHERE id = :i",
                         i=f["cred_a"]) == f["p"]


async def test_execute_refused_unless_local_auth(db, monkeypatch):
    f = await _fixture(db)
    monkeypatch.setattr(cm.constants, "AUTH_PROVIDER", "stack")
    with pytest.raises(cm.MigrationRefused):
        await cm.migrate(execute=True, partner_org_id=f["p"])


async def test_ambient_noise_file_follows_workflow(db):
    f = await _fixture(db)
    key = f"ambient-noise/{f['p']}/{f['wa']}/rain.wav"
    cfg = {"ambient_noise_configuration": {"enabled": True, "storage_key": key, "storage_backend": "s3"}}
    async with db.async_session() as s:
        await s.execute(text("UPDATE workflows SET workflow_configurations = CAST(:c AS JSON) WHERE id = :i"),
                        {"c": json.dumps(cfg), "i": f["wa"]})
        await s.execute(text("UPDATE workflow_definitions SET workflow_configurations = CAST(:c AS JSON) "
                             "WHERE workflow_id = :i"), {"c": json.dumps(cfg), "i": f["wa"]})
        await s.commit()
    copier = AsyncMock(return_value=True)
    report = await cm.migrate(execute=True, partner_org_id=f["p"], copy_object=copier)
    org_a = report["partners"][0]["clients"][0]["client_org_id"]
    new_key = f"ambient-noise/{org_a}/{f['wa']}/rain.wav"
    for sql in ("SELECT workflow_configurations::text FROM workflows WHERE id = :i",
                "SELECT workflow_configurations::text FROM workflow_definitions WHERE workflow_id = :i"):
        assert new_key in await _scalar(db, sql, i=f["wa"])
    copier.assert_any_await("s3", key, new_key)
    assert sum(1 for c in copier.await_args_list if c.args[1] == key) == 1  # copied once, not per version
