"""Storage keys sent back by clients must sit under the caller's org prefix."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from api.routes import campaign as campaign_routes
from api.routes import knowledge_base as kb_routes
from api.routes import s3_signed_url as s3_routes
from api.routes import workflow_recording as rec_routes
from api.schemas.knowledge_base import ProcessDocumentRequestSchema
from api.schemas.workflow_recording import (
    BatchRecordingCreateRequestSchema,
    RecordingCreateRequestSchema,
)
from api.services.campaign.sources.csv import CSVSyncService
from api.tasks import knowledge_base_processing as kb_task

CLIENT_ORG = 7  # act-as: selected_organization_id is the client org
PARTNER_ORG = 3
UUID = "11111111-1111-1111-1111-111111111111"


def _user(org=CLIENT_ORG, superuser=False):
    return SimpleNamespace(
        id=1, provider_id="p", selected_organization_id=org, is_superuser=superuser
    )


# ---- 1. knowledge base ----------------------------------------------------


@pytest.mark.parametrize(
    "key",
    [
        "transcripts/55.txt",
        f"knowledge_base/{PARTNER_ORG}/{UUID}/a.pdf",
        f"knowledge_base/{CLIENT_ORG}/other-uuid/a.pdf",
        f"knowledge_base/{CLIENT_ORG}/{UUID}/../../{PARTNER_ORG}/x/a.pdf",
    ],
)
async def test_process_document_rejects_foreign_key(key):
    create = AsyncMock()
    with patch.object(kb_routes.db_client, "create_document", create):
        with pytest.raises(HTTPException) as exc:
            await kb_routes.process_document(
                ProcessDocumentRequestSchema(document_uuid=UUID, s3_key=key),
                user=_user(),
            )
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "invalid_storage_key"
    create.assert_not_called()


async def test_process_document_accepts_own_org_key():
    key = f"knowledge_base/{CLIENT_ORG}/{UUID}/a.pdf"
    with (
        patch.object(
            kb_routes.db_client,
            "create_document",
            AsyncMock(
                return_value=SimpleNamespace(
                    id=9, created_at=datetime(2026, 1, 1), updated_at=datetime(2026, 1, 1)
                )
            ),
        ) as create,
        patch.object(kb_routes, "enqueue_job", AsyncMock()) as enq,
        patch.object(kb_routes, "capture_event"),
    ):
        res = await kb_routes.process_document(
            ProcessDocumentRequestSchema(document_uuid=UUID, s3_key=key),
            user=_user(),
        )
    assert res.id == 9
    create.assert_awaited_once()
    enq.assert_awaited_once()


async def test_kb_task_fails_document_with_foreign_key():
    update = AsyncMock()
    download = AsyncMock()
    with (
        patch.object(kb_task.db_client, "update_document_status", update),
        patch.object(kb_task.storage_fs, "adownload_file", download),
    ):
        await kb_task.process_knowledge_base_document(
            {}, 5, f"knowledge_base/{PARTNER_ORG}/{UUID}/a.pdf", CLIENT_ORG, "p"
        )
    update.assert_awaited_once()
    assert update.await_args.args[:2] == (5, "failed")
    download.assert_not_called()


# ---- 2. workflow recordings -----------------------------------------------


def _rec_req(key, rid="abc12345"):
    return BatchRecordingCreateRequestSchema(
        recordings=[
            RecordingCreateRequestSchema(
                recording_id=rid, transcript="hi", storage_key=key
            )
        ]
    )


@pytest.mark.parametrize(
    "key",
    [
        "recordings/55.wav",
        "recordings/7/user.wav",  # legacy run-7 artifact; run id collides with org id
        f"recordings/{PARTNER_ORG}/abc12345/a.wav",
        f"recordings/{CLIENT_ORG}/zzz/a.wav",
    ],
)
async def test_create_recordings_rejects_foreign_key(key):
    create = AsyncMock()
    with patch.object(rec_routes.db_client, "create_recording", create):
        with pytest.raises(HTTPException) as exc:
            await rec_routes.create_recordings(_rec_req(key), user=_user())
    assert exc.value.detail["code"] == "invalid_storage_key"
    create.assert_not_called()


async def test_create_recordings_accepts_own_org_key():
    rec = SimpleNamespace(
        id=1,
        recording_id="abc12345",
        workflow_id=None,
        organization_id=CLIENT_ORG,
        tts_provider=None,
        tts_model=None,
        tts_voice_id=None,
        transcript="hi",
        storage_key="k",
        storage_backend="minio",
        recording_metadata={},
        created_by=1,
        created_at=datetime(2026, 1, 1),
        is_active=True,
    )
    with patch.object(
        rec_routes.db_client, "create_recording", AsyncMock(return_value=rec)
    ) as create:
        await rec_routes.create_recordings(
            _rec_req(f"recordings/{CLIENT_ORG}/abc12345/a.wav"), user=_user()
        )
    create.assert_awaited_once()
    assert create.await_args.kwargs["organization_id"] == CLIENT_ORG


# PATCH /workflow-recordings/{id} only renames recording_id; it takes no storage key.


# ---- 3. campaign CSV source -----------------------------------------------


@pytest.mark.parametrize(
    "key",
    [
        f"campaigns/{PARTNER_ORG}/x.csv",
        "transcripts/55.txt",
        f"campaigns/{CLIENT_ORG}/../{PARTNER_ORG}/x.csv",
    ],
)
async def test_campaign_source_rejects_foreign_key(key):
    with pytest.raises(HTTPException) as exc:
        await campaign_routes._validate_campaign_source(
            source_type="csv",
            source_id=key,
            organization_id=CLIENT_ORG,
            telephony_configuration_id=None,
            workflow=None,
        )
    assert exc.value.detail["code"] == "invalid_storage_key"
    res = await CSVSyncService().validate_source(key, CLIENT_ORG)
    assert not res.is_valid


async def test_campaign_source_accepts_own_org_key():
    svc = CSVSyncService()
    with patch.object(
        svc,
        "_fetch_csv_data",
        AsyncMock(return_value=[["phone_number"], ["+15550001"]]),
    ):
        res = await svc.validate_source(
            f"campaigns/{CLIENT_ORG}/u_x.csv", CLIENT_ORG, require_e164=True
        )
    assert res.is_valid


# ---- 4. voicemail_detections metadata -------------------------------------


async def test_voicemail_metadata_denied_to_user_allowed_to_superuser():
    key = "voicemail_detections/anything.json"
    with pytest.raises(HTTPException) as exc:
        await s3_routes.get_file_metadata(key=key, user=_user())
    assert exc.value.status_code == 403
    with patch.object(
        s3_routes.storage_fs, "aget_file_metadata", AsyncMock(return_value={"a": 1})
    ):
        res = await s3_routes.get_file_metadata(key=key, user=_user(superuser=True))
    assert res["metadata"] == {"a": 1}
