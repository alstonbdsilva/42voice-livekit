from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes.workflow import router
from api.services.auth.depends import get_user, get_user_for_workflow
from api.services.billing.access import require_billing_write
from api.services.storage_keys import ambient_noise_config_for_org

ORG = 11


def _client():
    app = FastAPI()
    app.include_router(router)
    user = SimpleNamespace(id=1, provider_id="p", selected_organization_id=ORG)
    app.dependency_overrides[get_user] = lambda: user
    app.dependency_overrides[get_user_for_workflow] = lambda: user
    app.dependency_overrides[require_billing_write] = lambda: None
    return TestClient(app)


def _put(key):
    with patch("api.routes.workflow.db_client") as db, patch(
        "api.routes.workflow.apply_external_pbx_mapping_policy",
        new=AsyncMock(side_effect=lambda cfg, **_: cfg),
    ):
        db.get_workflow = AsyncMock(return_value=None)
        db.update_workflow = AsyncMock(side_effect=ValueError("stop"))
        r = _client().put(
            "/workflow/5",
            json={
                "name": "x",
                "workflow_configurations": {
                    "ambient_noise_configuration": {
                        "enabled": True,
                        "storage_key": key,
                        "storage_backend": "s3",
                    }
                },
            },
        )
        return r, db


def test_update_rejects_foreign_key():
    for key in ("recordings/9.wav", "ambient-noise/12/x.wav", f"ambient-noise/{ORG}/../12/x.wav"):
        r, db = _put(key)
        assert r.status_code == 403, (key, r.text)
        assert r.json()["detail"]["code"] == "invalid_storage_key"
        db.update_workflow.assert_not_called()


def test_update_accepts_own_org_key():
    r, db = _put(f"ambient-noise/{ORG}/abc/x.wav")
    assert r.status_code != 403
    db.update_workflow.assert_called_once()


def test_load_time_guard():
    own = {"enabled": True, "storage_key": f"ambient-noise/{ORG}/a.wav", "storage_backend": "s3"}
    assert ambient_noise_config_for_org(own, ORG) == own
    bad = {**own, "storage_key": "recordings/1.wav"}
    assert "storage_key" not in ambient_noise_config_for_org(bad, ORG)
    assert ambient_noise_config_for_org(None, ORG) is None
