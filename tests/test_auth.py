from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from logentra_server.app import create_app
from logentra_server.config import Settings
from test_modules import database_url as database_url


@pytest.fixture
def users_client(tmp_path) -> TestClient:
    settings = Settings(
        database_url=f"sqlite:///{tmp_path}/users.db",
        open_browser=False,
        auth_mode="users",
        bootstrap_admin_username="admin",
        bootstrap_admin_password="adminpass1",
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as c:
        yield c


def _login(client: TestClient, username="admin", password="adminpass1") -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_users_mode_requires_login(users_client: TestClient):
    assert users_client.get("/api/health").json()["auth_mode"] == "users"
    r = users_client.get("/api/bootstrap")
    assert r.status_code == 401
    r = users_client.get("/api/equipment")
    assert r.status_code == 401


def test_login_success_and_bad_password(users_client: TestClient):
    bad = users_client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
    assert bad.status_code == 401
    body = _login(users_client)
    assert body["token"]
    assert body["user"]["username"] == "admin"
    assert "users.manage" in body["user"]["permissions"]
    me = users_client.get("/api/auth/me", headers=_auth(body["token"]))
    assert me.status_code == 200
    assert me.json()["username"] == "admin"


def test_permission_denials(users_client: TestClient):
    admin = _login(users_client)
    # create a viewer and a technician
    r = users_client.post(
        "/api/users",
        headers=_auth(admin["token"]),
        json={"username": "view", "password": "viewpass1", "role": "viewer"},
    )
    assert r.status_code == 201, r.text
    r = users_client.post(
        "/api/users",
        headers=_auth(admin["token"]),
        json={"username": "tech", "password": "techpass1", "role": "technician"},
    )
    assert r.status_code == 201, r.text

    view = _login(users_client, "view", "viewpass1")
    vh = _auth(view["token"])
    assert users_client.get("/api/equipment", headers=vh).status_code == 200
    assert users_client.post("/api/equipment", headers=vh, json={"values": {"fld_tag": "X"}}).status_code == 403
    assert users_client.post("/api/demo", headers=vh).status_code == 403
    assert users_client.get("/api/users", headers=vh).status_code == 403
    assert users_client.post("/api/work-orders", headers=vh, json={"title": "Nope"}).status_code == 403

    tech = _login(users_client, "tech", "techpass1")
    th = _auth(tech["token"])
    wo = users_client.post("/api/work-orders", headers=th, json={"title": "Inspect P-101"})
    assert wo.status_code == 201, wo.text
    wid = wo.json()["id"]
    # technician cannot assign or close
    assert users_client.post(f"/api/work-orders/{wid}/assign", headers=th, json={"assignee_id": tech["user"]["id"]}).status_code == 403
    closed = users_client.post(f"/api/work-orders/{wid}/transition", headers=th, json={"status": "closed"})
    assert closed.status_code == 403
    # but can move open -> in_progress
    moved = users_client.post(f"/api/work-orders/{wid}/transition", headers=th, json={"status": "in_progress"})
    assert moved.status_code == 200, moved.text
    assert users_client.get("/api/users", headers=th).status_code == 403


def test_api_key_bound_to_user(users_client: TestClient):
    admin = _login(users_client)
    created = users_client.post(
        f"/api/users/{admin['user']['id']}/api-keys",
        headers=_auth(admin["token"]),
        json={"name": "ci"},
    )
    assert created.status_code == 201, created.text
    raw = created.json()["key"]
    assert raw.startswith("lbk_")
    r = users_client.get("/api/auth/me", headers={"X-API-Key": raw})
    assert r.status_code == 200
    assert r.json()["username"] == "admin"
    # revoke
    kid = created.json()["id"]
    users_client.delete(f"/api/users/{admin['user']['id']}/api-keys/{kid}", headers=_auth(admin["token"]))
    assert users_client.get("/api/auth/me", headers={"X-API-Key": raw}).status_code == 401


def test_custom_role(users_client: TestClient):
    admin = _login(users_client)
    role = users_client.post(
        "/api/roles",
        headers=_auth(admin["token"]),
        json={"name": "planner", "permissions": ["equipment.read", "workorders.read", "workorders.create"]},
    )
    assert role.status_code == 201, role.text
    user = users_client.post(
        "/api/users",
        headers=_auth(admin["token"]),
        json={"username": "plan", "password": "planpass1", "role": "planner"},
    )
    assert user.status_code == 201
    plan = _login(users_client, "plan", "planpass1")
    h = _auth(plan["token"])
    assert users_client.post("/api/work-orders", headers=h, json={"title": "Plan job"}).status_code == 201
    assert users_client.post("/api/equipment", headers=h, json={"values": {"fld_tag": "Z"}}).status_code == 403


def test_audit_records_user(users_client: TestClient):
    admin = _login(users_client)
    users_client.post("/api/equipment", headers=_auth(admin["token"]), json={"id": "eq_a", "values": {"fld_tag": "A-1"}})
    rows = users_client.get("/api/audit?limit=20", headers=_auth(admin["token"])).json()
    assert any(r.get("actor") == "admin" and r.get("user_id") == admin["user"]["id"] for r in rows)


def _add_user(client, headers, username, role="technician"):
    response = client.post("/api/users", headers=headers, json={
        "username": username, "password": "workshop-example", "role": role,
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_last_active_manager_guards(client):
    admin = _add_user(client, {}, "northbrook_admin", "admin")
    path = f"/api/users/{admin['id']}"
    assert client.delete(path).status_code == 409
    assert client.patch(path, json={"role": "technician"}).status_code == 409
    assert client.patch(path, json={"is_active": False}).status_code == 409
    assert client.patch(path, json={"email": "northbrook@example.invalid"}).status_code == 200
    assert _add_user(client, {}, "backup_admin", "admin")["is_active"]
    assert client.delete(path).status_code == 200


def test_self_demotion_and_deactivation(users_client):
    login = _login(users_client)
    headers = _auth(login["token"])
    path = f"/api/users/{login['user']['id']}"
    assert users_client.delete(path, headers=headers).status_code == 400
    assert users_client.patch(path, headers=headers, json={"is_active": False}).status_code == 409
    assert users_client.patch(path, headers=headers, json={"role": "technician"}).status_code == 409
    backup = _add_user(users_client, headers, "backup_admin", "admin")
    backup_path = f"/api/users/{backup['id']}"
    secondary = _auth(_login(users_client, "backup_admin", "workshop-example")["token"])
    assert users_client.patch(backup_path, headers=secondary, json={"is_active": False}).status_code == 200
    assert users_client.patch(backup_path, headers=headers, json={"is_active": True}).status_code == 200
    assert users_client.patch(path, headers=headers, json={"role": "technician"}).status_code == 200
    assert users_client.patch(backup_path, headers=secondary, json={"is_active": False}).status_code == 409


def test_last_manager_can_have_a_custom_role(client):
    response = client.post("/api/roles", json={"name": "Northbrook manager", "permissions": ["users.manage"]})
    assert response.status_code == 201
    role = response.json()
    manager = _add_user(client, {}, "northbrook_manager", role["name"])
    assert client.patch(f"/api/roles/{role['id']}", json={"permissions": []}).status_code == 409
    assert client.delete(f"/api/users/{manager['id']}").status_code == 409


def test_reset_requires_change_for_sessions_and_bound_keys(users_client):
    from logentra_server.models import AuditLog
    from logentra_server.utils import loads

    admin = _auth(_login(users_client)["token"])
    tech = _add_user(users_client, admin, "pump_technician")
    user_path = f"/api/users/{tech['id']}"
    prior = _auth(_login(users_client, tech["username"], "workshop-example")["token"])
    key_response = users_client.post(user_path + "/api-keys", headers=admin, json={"name": "Pump rounds"})
    assert key_response.status_code == 201
    raw_key = key_response.json()["key"]
    bound_key = {"X-API-Key": raw_key}
    reset = users_client.post(user_path + "/reset-password", headers=admin, json={})
    assert reset.status_code == 200 and reset.headers["Cache-Control"] == "no-store"
    temporary = reset.json()["temporary_password"]
    assert len(temporary) >= 8
    assert users_client.get("/api/auth/me", headers=prior).status_code == 401
    assert users_client.get("/api/equipment", headers=bound_key).status_code == 403
    assert users_client.get(user_path, headers=admin).json()["must_change_password"]

    login = _login(users_client, tech["username"], temporary)
    assert login["user"]["must_change_password"]
    limited = _auth(login["token"])
    second = _auth(_login(users_client, tech["username"], temporary)["token"])
    assert users_client.get("/api/auth/me", headers=limited).json()["must_change_password"]
    assert users_client.get("/api/bootstrap", headers=limited).status_code == 403
    assert users_client.get(user_path + "/api-keys", headers=limited).status_code == 403
    assert users_client.post("/api/auth/logout", headers=second).status_code == 200
    change = users_client.post("/api/auth/change-password", headers=limited, json={
        "current_password": temporary, "new_password": "northbrook-new-example",
    })
    assert change.json() == {"ok": True}
    assert users_client.get("/api/auth/me", headers=limited).status_code == 401
    assert users_client.get("/api/equipment", headers=bound_key).status_code == 200
    fresh = _login(users_client, tech["username"], "northbrook-new-example")
    assert fresh["user"]["must_change_password"] is False
    with users_client.app.state.SessionLocal() as db:
        entries = db.query(AuditLog).all()
        assert all(temporary not in (row.detail or "") and raw_key not in (row.detail or "") for row in entries)
        changes = [loads(row.detail) for row in entries if row.entity_id == tech["id"] and row.action == "update"]
        assert changes == [{"fields": ["password", "must_change_password"]}] * 2


def test_own_api_keys_are_listed_and_revoked(users_client):
    admin = _login(users_client)
    admin_headers = _auth(admin["token"])
    tech = _add_user(users_client, admin_headers, "rounds_technician")
    path = f"/api/users/{tech['id']}/api-keys"
    key = users_client.post(path, headers=admin_headers, json={"name": "Rounds"}).json()
    other_path = f"/api/users/{admin['user']['id']}/api-keys"
    other = users_client.post(other_path, headers=admin_headers, json={"name": "Backup"}).json()
    headers = _auth(_login(users_client, tech["username"], "workshop-example")["token"])
    rows = users_client.get(path, headers=headers).json()
    row, = rows
    assert row["id"] == key["id"] and "key" not in row and "key_hash" not in row
    assert users_client.get(other_path, headers=headers).status_code == 403
    assert users_client.delete(f"{other_path}/{other['id']}", headers=headers).status_code == 403
    assert users_client.delete(f"{path}/{other['id']}", headers=headers).status_code == 404
    for target in (path, other_path):
        assert users_client.post(target, headers=headers, json={"name": "Denied"}).status_code == 403
    assert users_client.delete(f"{path}/{key['id']}", headers=headers).status_code == 200
    assert users_client.get(path, headers=headers).json()[0]["revoked"]


def test_audit_filters_apply_to_paged_and_limit_forms(users_client):
    from logentra_server.models import AuditLog

    admin = _auth(_login(users_client)["token"])
    supervisor = _add_user(users_client, admin, "shift_supervisor", "supervisor")
    site = users_client.post("/api/sites", json={"name": "Northbrook Works"}, headers=admin).json()
    response = users_client.patch(f"/api/users/{supervisor['id']}", json={"site_id": site["id"]}, headers=admin)
    assert response.status_code == 200
    tech = _add_user(users_client, admin, "rounds_operator")
    with users_client.app.state.SessionLocal.begin() as db:
        for identifier, ts, actor, action in (
            ("audit_first", "2026-01-29T00:00:00Z", "shift_supervisor", "update"),
            ("audit_second", "2026-01-29T23:59:59Z", "shift_supervisor", "update"),
            ("audit_after", "2026-01-30T00:00:00Z", "shift_supervisor", "update"),
            ("audit_other", "2026-01-29T21:00:00Z", "rounds_operator", "create"),
        ):
            db.add(AuditLog(id=identifier, ts=ts, actor=actor, action=action, entity_type="user", entity_id=tech["id"]))
    headers = _auth(_login(users_client, supervisor["username"], "workshop-example")["token"])
    params = {"actor": "shift_supervisor", "action": "update", "entity_type": "user", "entity_id": tech["id"],
              "since": "2026-01-29", "until": "2026-01-29"}
    assert [row["id"] for row in users_client.get("/api/audit", headers=headers, params={**params, "limit": 1}).json()] == ["audit_second"]
    page = users_client.get("/api/audit", headers=headers, params={**params, "page": 2, "page_size": 1}).json()
    assert page["total"] == 2 and [row["id"] for row in page["items"]] == ["audit_first"]
    assert users_client.get("/api/audit", headers=headers, params={"since": "2026-01-30", "until": "2026-01-29"}).status_code == 422
    assert users_client.get("/api/audit", headers=_auth(_login(users_client, tech["username"], "workshop-example")["token"])).status_code == 403


def test_user_audit_only_includes_changed_fields(users_client):
    admin = _auth(_login(users_client)["token"])
    tech = _add_user(users_client, admin, "inspection_technician")
    path = f"/api/users/{tech['id']}"
    result = users_client.patch(path, headers=admin, json={"email": "operator@example.invalid", "role": "technician"})
    assert result.status_code == 200
    entries = users_client.get("/api/audit", headers=admin, params={"entity_id": tech["id"], "action": "update"}).json()
    entry, = entries
    assert entry["detail"] == {"fields": ["email"]}


def test_password_flag_migration_preserves_existing_users(database_url):
    from alembic import command
    from sqlalchemy import inspect, text

    from logentra_server.database import alembic_config, make_engine

    engine = make_engine(database_url)
    config = alembic_config(database_url)
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0012_reading_contract")
            connection.execute(text("""
                INSERT INTO roles (id, name, built_in, permissions, created_at, updated_at)
                VALUES ('migration-role', 'rounds', 0, '[]', '2025-03-01', '2025-03-01')
            """))
            connection.execute(text("""
                INSERT INTO users (id, username, password_hash, role_id, is_active, created_at, updated_at)
                VALUES ('migration-user', 'rounds_operator', 'fixture-hash', 'migration-role', 1, '2025-03-01', '2025-03-01')
            """))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0013_must_change_password")
            assert connection.execute(text("SELECT must_change_password FROM users")).scalar_one() == 0
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, "0012_reading_contract")
            assert "must_change_password" not in {column["name"] for column in inspect(connection).get_columns("users")}
            assert connection.execute(text("SELECT username FROM users")).scalar_one() == "rounds_operator"
    finally:
        engine.dispose()
