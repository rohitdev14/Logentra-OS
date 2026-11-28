from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from logentra_mcp import READ_PERMISSIONS
from logentra_mcp.__main__ import check_token, main
from logentra_mcp.client import LogentraClient
from logentra_mcp.config import Config
from logentra_mcp.server import build_server
from logentra_server import authz
from logentra_server.app import create_app
from logentra_server.auth import BUILTIN_ROLES, authenticate
from logentra_server.models import ApiKey, DocumentApprovalStep

from test_auth import _auth, _login
from test_shiftlog import rostered_shift


@pytest.fixture
def users(settings):
    settings = settings.model_copy(update={
        "auth_mode": "users", "bootstrap_admin_username": "admin",
        "bootstrap_admin_password": "adminpass1", "api_key": "legacy-fixture-only",
    })
    with TestClient(create_app(settings), base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        yield client


@pytest.fixture
def admin(users):
    return _login(users)


def key_path(user):
    return f"/api/users/{user['id']}/api-keys"


def issue(users, admin, user=None, **body):
    response = users.post(key_path(user or admin["user"]), headers=_auth(admin["token"]), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def create_user(users, admin, **body):
    response = users.post("/api/users", headers=_auth(admin["token"]), json={
        "password": "fixture-viewer-pass", **body,
    })
    assert response.status_code == 201, response.text
    return response.json()


def mcp_bridge(users, key):
    return LogentraClient(Config(str(users.base_url), key), users)


def test_key_role_privileges_validation_and_audit(users, admin):
    assert READ_PERMISSIONS == set(BUILTIN_ROLES["viewer"][1])
    viewer = issue(users, admin, name="MCP read-only key", role="viewer")
    headers = _auth(viewer["key"])
    assert users.get("/api/equipment", headers=headers).status_code == 200
    assert users.post("/api/equipment", headers=headers, json={}).status_code == 403
    assert users.post("/api/work-orders", headers=headers, json={}).status_code == 403
    assert users.get("/api/users", headers=headers).status_code == 403
    identity = users.get("/api/auth/me", headers=headers).json()
    assert identity["role"] == viewer["role"] == "viewer"
    assert set(identity["permissions"]) == READ_PERMISSIONS

    default = issue(users, admin)
    assert default["role"] == "admin"
    assert users.get("/api/users", headers=_auth(default["key"])).status_code == 200

    limited = create_user(users, admin, username="viewer", role="viewer")
    admin_headers = _auth(admin["token"])
    elevated = users.post(key_path(limited), headers=admin_headers, json={"role": "admin"})
    assert elevated.status_code == 400
    assert elevated.json()["detail"] == "A key cannot have more access than its user"
    for role in ({"role": "unknown"}, {"role_id": "unknown"}):
        assert users.post(key_path(limited), headers=admin_headers, json=role).status_code == 400

    path = key_path(admin["user"])
    keys = users.get(path, headers=admin_headers).json()
    assert {(key["id"], key["role"]) for key in keys} == {(viewer["id"], "viewer"), (default["id"], "admin")}
    assert next(key for key in keys if key["id"] == viewer["id"])["last_used_at"]
    assert users.delete(f"{path}/{viewer['id']}", headers=admin_headers).status_code == 200
    assert users.get("/api/auth/me", headers=headers).status_code == 401
    audit = users.get("/api/audit", headers=admin_headers, params={"entity_type": "api_key"})
    rows = {row["action"]: row for row in audit.json() if row["entity_id"] == viewer["id"]}
    assert rows["create"]["detail"] == {"name": viewer["name"], "role": "viewer", "expires_at": viewer["expires_at"]}
    assert rows["revoke"]["actor"] == "admin"
    assert viewer["key"] not in audit.text

    with users.app.state.SessionLocal.begin() as db:
        db.get(ApiKey, default["id"]).role_id = None
    assert users.get("/api/users", headers=_auth(default["key"])).status_code == 200


def test_role_changes_never_widen_a_key(users, admin):
    headers = _auth(admin["token"])
    user = create_user(users, admin, username="operator", role="technician")
    key = issue(users, admin, user)
    assert users.patch(f"/api/users/{user['id']}", headers=headers, json={"role": "viewer"}).status_code == 200
    identity = users.get("/api/auth/me", headers=_auth(key["key"])).json()
    assert identity["role"] == "technician"
    assert set(identity["permissions"]) == READ_PERMISSIONS

    response = users.post("/api/roles", headers=headers, json={"name": "equipment_only", "permissions": ["equipment.read"]})
    assert response.status_code == 201, response.text
    role_id = response.json()["id"]
    custom = issue(users, admin, role_id=role_id)
    custom_headers = _auth(custom["key"])
    assert users.get("/api/auth/me", headers=custom_headers).json()["permissions"] == ["equipment.read"]
    assert users.delete(f"/api/roles/{role_id}", headers=headers).status_code == 200
    assert users.get("/api/auth/me", headers=custom_headers).status_code == 401


def test_key_role_cannot_grant_another_roles_assignments(users, admin):
    headers = _auth(admin["token"])
    for name in ("reviewer", "backup_reviewer"):
        response = users.post("/api/roles", headers=headers, json={
            "name": name, "permissions": ["documents.approve", "shiftlog.read"],
        })
        assert response.status_code == 201, response.text
    reviewer = create_user(users, admin, username="reviewer", role="reviewer")
    key = issue(users, admin, reviewer, role="backup_reviewer")
    with users.app.state.SessionLocal() as db:
        principal = authenticate(db, users.app.state.settings, x_api_key=key["key"], authorization=None)
    assert principal.role_name == "backup_reviewer"
    assert principal.can("documents.approve")
    step = DocumentApprovalStep(assignee_type="role", role_name="backup_reviewer")
    assert not authz.can_act_on_step(principal, step)
    assert not authz.is_waiting_on(principal, step)
    handover = SimpleNamespace(status="signed_off", escalated_to="backup_reviewer")
    shift = SimpleNamespace(lead_user_id=None)
    assert not authz.can_see_handover_notification(principal, handover, shift, shift)


@pytest.mark.asyncio
async def test_real_http_api_through_mcp(users, admin):
    headers = _auth(admin["token"])
    assert users.post("/api/demo", headers=headers).status_code == 200
    users.headers.update(headers)
    try:
        shift = rostered_shift(users, with_incoming=False)
    finally:
        users.headers.pop("Authorization")
    entry = users.post(f"/api/shifts/{shift['id']}/entries", headers=headers, json={"title": "Pump round"})
    assert entry.status_code == 201, entry.text
    entry_id = entry.json()["id"]
    attachment = users.post(f"/api/shift-log-entries/{entry_id}/attachments", headers=headers,
                            files={"file": ("round.txt", b"Pump inspected")})
    assert attachment.status_code == 201, attachment.text

    now = datetime.now(timezone.utc)
    for minutes, value in [(7, 53), (15, 52)]:
        event = users.post("/api/readings", headers=headers, json={
            "tag": "P-101", "parameter": "flow", "value": value, "ts": (now - timedelta(minutes=minutes)).isoformat(),
        })
        assert event.status_code == 201, event.text

    viewer = issue(users, admin, role="viewer")
    bridge = mcp_bridge(users, viewer["key"])
    assert check_token(bridge, Config(str(users.base_url), viewer["key"]))["role"] == "viewer"
    async with Client(build_server(bridge)) as client:
        async def call(name, **kwargs):
            result = await client.call_tool(name, kwargs)
            assert not result.is_error, result
            return result.structured_content

        equipment = await call("get_equipment", id_or_tag="P-101")
        assert equipment["values"]["Category"] == "Pump"
        assert any(parameter["key"] == "flow" for parameter in equipment["params"])
        assert (await call("list_equipment", q="P-101"))["items"][0]["id"] == "eq_p101"
        readings = await call("get_readings", id_or_tag="P-101", parameter="flow")
        assert [row["ts"] for row in readings["items"]] == sorted(row["ts"] for row in readings["items"])
        assert {52, 53} <= {row["value"] for row in readings["items"]}
        log = (await call("list_shift_log_entries", q="Pump round"))["items"][0]
        assert log["attachment_names"] == ["round.txt"] and "author_id" not in log
        jobs = (await call("list_work_orders", q="P-101"))["items"]
        order = await call("get_work_order", id=jobs[0]["id"])
        assert order["tag"] == "P-101" and order["description"]
        document = (await call("list_documents", q="P-101"))["items"][0]["current_version"]
        assert document["filename"].endswith(".pdf") and "storage_path" not in document
        assert (await call("search", query="P-101"))["documents"]["items"]

        assert users.delete(f"{key_path(admin['user'])}/{viewer['id']}", headers=headers).status_code == 200
        denied = await client.call_tool("list_equipment", {})
        assert denied.is_error and denied.content[0].text.startswith("Logentra rejected the token (401): ")

    moved = users.patch("/api/equipment/eq_p101", headers=headers, json={"area_id": "area_nbk_1"})
    assert moved.status_code == 200, moved.text
    scoped_user = create_user(users, admin, username="scoped", role="viewer",
                              site_id="site_northbrook", area_id="area_nbk_1")
    scoped = issue(users, admin, scoped_user, role="viewer")
    async with Client(build_server(mcp_bridge(users, scoped["key"]))) as client:
        listed = (await client.call_tool("list_equipment", {})).structured_content
        assert [row["tag"] for row in listed["items"]] == ["P-101"]
        assert listed["items"][0]["area_id"] == "area_nbk_1"
        denied = await client.call_tool("get_equipment", {"id_or_tag": "eq_m204"})
        assert denied.is_error and "(404)" in denied.content[0].text
        logs = (await client.call_tool("list_shift_log_entries", {})).structured_content
        assert logs["items"] == []


@pytest.mark.asyncio
async def test_expired_and_permission_error(users, admin):
    viewer = issue(users, admin, role="viewer")
    with users.app.state.SessionLocal.begin() as db:
        db.get(ApiKey, viewer["id"]).expires_at = "2001-01-01T00:00:00Z"
    async with Client(build_server(mcp_bridge(users, viewer["key"]))) as client:
        expired = await client.call_tool("list_documents", {})
        assert expired.is_error
        assert expired.content[0].text == (
            "Logentra rejected the token (401): API key expired. It may be revoked or expired; create a new read-only key."
        )

    headers = _auth(admin["token"])
    role = users.post("/api/roles", headers=headers, json={"name": "equipment_only", "permissions": ["equipment.read"]})
    limited = issue(users, admin, role_id=role.json()["id"])
    async with Client(build_server(mcp_bridge(users, limited["key"]))) as client:
        denied = await client.call_tool("list_documents", {})
        assert denied.is_error and denied.content[0].text.startswith("The token's role is not allowed to read this (403): ")


def test_check_with_actual_roles(users, admin, client, monkeypatch, capsys):
    technician = create_user(users, admin, username="tech", role="technician")
    cases = [
        (users, issue(users, admin, role="viewer")["key"], True),
        (users, issue(users, admin)["key"], False),
        (users, issue(users, admin, technician)["key"], False),
        (users, users.app.state.settings.api_key, False),
        (client, "invalid-open-mode-token", False),
    ]
    for http, token, read_only in cases:
        monkeypatch.setenv("LOGENTRA_URL", str(http.base_url))
        monkeypatch.setenv("LOGENTRA_TOKEN", token)
        monkeypatch.delenv("LOGENTRA_MCP_ALLOW_BROAD_TOKEN", raising=False)
        monkeypatch.setattr("logentra_mcp.__main__.LogentraClient", lambda config: LogentraClient(config, http))
        assert main(["--check"]) == (0 if read_only else 2)
        out, err = capsys.readouterr()
        assert token not in out + err
        if read_only:
            assert "role viewer | scope global | permissions 7" in out and not err
        else:
            assert "This token can do more than read" in err and not out
            monkeypatch.setenv("LOGENTRA_MCP_ALLOW_BROAD_TOKEN", "1")
            assert main(["--check"]) == 0
            out, err = capsys.readouterr()
            assert "WARNING: Broad token explicitly allowed" in err and token not in out + err
