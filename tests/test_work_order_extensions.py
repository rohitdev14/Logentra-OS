from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import event, inspect, text

from logentra_server import modules, workorders
from logentra_server.app import create_app
from logentra_server.models import AuditLog, WorkOrder, WebhookDelivery
from logentra_server.work_order_extensions import (
    Requirement, Transition, WorkOrderBlocked, WorkOrderExtension, check_guards, payloads,
)

from test_modules import browser, database_url as database_url

SEARCH_PATH = Path(__file__).with_name("modules")
MODULE = "seam_work_order_ext"
PERMISSION = MODULE + ".read"
PANEL = MODULE + ".comments"


@pytest.fixture
def extended(settings):
    settings.role = "web"
    settings.modules.enabled = [MODULE]
    settings.modules.search_paths = [SEARCH_PATH]
    with modules.use_modules(settings):
        with browser(create_app(settings)) as client:
            yield client


def create(client, **data):
    response = client.post("/api/work-orders", json={"title": "Inspect P-101", **data})
    assert response.status_code == 201, response.text
    return response.json()


def equipment(client):
    response = client.post("/api/equipment", json={"tag": "P-101"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_guard_stages_no_update_and_webhooks_include_payload(extended):
    client = extended
    assert client.get("/api/bootstrap").json()["workOrderPanels"] == [
        {"name": MODULE, "key": PANEL, "title": "Comment check", "permission": PERMISSION,
         "script": f"/modules/{MODULE}/panel.js"},
    ]
    hook = client.post("/api/webhooks", json={"url": "http://127.0.0.1:9/fictional",
                                             "events": ["workorder.created", "workorder.closed"]})
    assert hook.status_code == 201
    order = create(client, equipment_id=equipment(client))
    path = f"/api/work-orders/{order['id']}"
    assert order["extensions"] == {PANEL: {"comments": 0}}
    payload = {"detail": "This work order cannot move to done yet.", "requirements": [
        {"code": MODULE + ".comment_required", "message": "Add a comment before completing.", "panel": PANEL},
    ]}
    for verb, url, body in (("PATCH", path, {"status": "done", "title": "Changed", "priority": "urgent"}),
                            ("POST", path + "/transition", {"status": "done"})):
        response = client.request(verb, url, json=body)
        assert response.status_code == 409 and response.json() == payload
    assert client.get(path).json() == order
    with client.app.state.SessionLocal() as db:
        assert db.query(AuditLog).filter_by(entity_id=order["id"], action="update").count() == 0
        assert db.query(WebhookDelivery).count() == 1
    assert client.post(path + "/comments", json={"body": "Check the coupling."}).status_code == 201
    response = client.post(path + "/transition", json={"status": "done"})
    assert response.status_code == 200 and response.json()["extensions"][PANEL]["comments"] == 1
    response = client.patch(path, json={"status": "closed", "work_type": "inspection"})
    # The payload applies to the order's saved type.
    assert response.status_code == 200 and "extensions" not in response.json()
    another = create(client, equipment_id=order["equipment_id"], status="done")
    assert client.post(f"/api/work-orders/{another['id']}/transition", json={"status": "closed"}).status_code == 200
    from logentra_server.utils import loads

    with client.app.state.SessionLocal() as db:
        updates = [loads(item.detail) for item in db.query(AuditLog).filter_by(entity_id=order["id"], action="update")]
        assert {"from": "done", "to": "closed", "work_type": {"from": "corrective", "to": "inspection"}} in updates
        messages = [loads(row.payload)["work_order"] for row in db.query(WebhookDelivery)]
        assert any(row["work_type"] == "corrective" and row["extensions"] == {PANEL: {"comments": 0}}
                   and row["status"] == "open" for row in messages)
        assert any(row["work_type"] == "corrective" and row["extensions"] == {PANEL: {"comments": 0}}
                   and row["status"] == "closed" for row in messages)


def test_types_create_patch_filter_and_default(settings):
    settings.role = "web"
    settings.modules.enabled = []
    with browser(create_app(settings)) as client:
        assert client.get("/api/bootstrap").json()["workOrderPanels"] == []
        order = create(client)
        assert order["work_type"] == "corrective" and "extensions" not in order
        for kind in workorders.WORK_TYPES:
            original = create(client, work_type=f" {kind.upper()} ")
            assert original["work_type"] == kind
            path = f"/api/work-orders/{order['id']}"
            assert client.patch(path, json={"work_type": kind}).json()["work_type"] == kind
            assert client.get(path).json()["work_type"] == kind
            listed = client.get("/api/work-orders", params={"work_type": kind}).json()["items"]
            assert len(listed) == 2 and all(row["work_type"] == kind for row in listed)
        assert client.get("/api/work-orders?work_type=unknown").status_code == 400
        assert client.post("/api/work-orders", json={"title": "Inspect P-101", "work_type": "unknown"}).status_code == 400
        assert client.patch(path, json={"work_type": "unknown"}).status_code == 400


def test_permission_scopes_payload_and_type(settings):
    settings.role = "web"
    settings.auth_mode = "users"
    settings.bootstrap_admin_username = "admin"
    settings.bootstrap_admin_password = "northbrook-pass"
    settings.modules.enabled = [MODULE]
    settings.modules.search_paths = [SEARCH_PATH]
    with modules.use_modules(settings), browser(create_app(settings)) as client:
        def login(username):
            response = client.post("/api/auth/login", json={"username": username, "password": "northbrook-pass"})
            assert response.status_code == 200, response.text
            client.headers["Authorization"] = "Bearer " + response.json()["token"]

        login("admin")
        site = client.post("/api/sites", json={"name": "Northbrook Works"}).json()["id"]
        eq = client.post("/api/equipment", json={"tag": "P-101", "site_id": site}).json()["id"]
        for name, role, scope in (("pump-tech", "technician", None), ("lead", "supervisor", None),
                                  ("scoped-lead", "supervisor", site), ("viewer", "viewer", None)):
            response = client.post("/api/users", json={"username": name, "role": role, "site_id": scope,
                                                       "password": "northbrook-pass"})
            assert response.status_code == 201, response.text
        order = create(client, equipment_id=eq)
        path = "/api/work-orders/" + order["id"]
        login("viewer")
        assert "extensions" not in client.get(path).json()
        assert client.get("/api/bootstrap").json()["workOrderPanels"] == []
        login("pump-tech")
        assert PANEL in client.get(path).json()["extensions"]
        assert create(client, work_type="inspection")["work_type"] == "inspection"
        assert client.patch(path, json={"work_type": "preventive"}).status_code == 403
        login("scoped-lead")
        assert client.patch(path, json={"work_type": "preventive"}).status_code == 403
        assert client.post("/api/work-orders", json={"title": "Inspect P-101", "work_type": "inspection"}).status_code == 403
        assert create(client)["work_type"] == "corrective"
        login("lead")
        assert client.patch(path, json={"work_type": "preventive"}).status_code == 200


def test_guard_order_force_fail_closed_and_batch(extended, monkeypatch):
    import sys
    from logentra_server import work_order_extensions as ext

    manifest, = modules.current()
    seam = next(module for module in tuple(sys.modules.values()) if getattr(module, "MANIFEST", None) is manifest)
    eq = equipment(extended)
    orders = [create(extended, equipment_id=eq, status="closed") for _ in range(25)]
    with extended.app.state.SessionLocal() as db:
        items = db.query(WorkOrder).all()
        seam.CALLS.clear()
        statements = []

        def record(_conn, _cursor, statement, *_args):
            statements.append(statement)

        event.listen(db.get_bind(), "before_cursor_execute", record)
        try:
            assert len(payloads(db, items)) == 25
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", record)
        assert len(seam.CALLS) == len(statements) == 1 and len(seam.CALLS[0]) == 25
        order = db.get(WorkOrder, orders[0]["id"])
        before = (order.status, order.title, order.priority, order.updated_at)
        guards = []
        first = Requirement("northbrook.first", "Review this order.")
        second = Requirement("northbrook.second", "Confirm the work.")

        def guard(_db, _order, transition, principal):
            guards.append((transition, principal))
            return first, second

        base = WorkOrderExtension("northbrook.check", "Check", "workorders.read", panel=False, guard=guard)
        twin = replace(base, key="northbrook.other", guard=lambda *_: (first,))
        ignore = replace(base, key="northbrook.ignore", applies=lambda _order: False)
        monkeypatch.setattr(ext, "registered", lambda: (("northbrook", base), ("northbrook", twin), ("northbrook", ignore)))
        with pytest.raises(ValueError, match="Cannot transition from closed to open"):
            workorders.update_work_order(db, order, {"status": "open", "title": "Changed"})
        assert not guards
        with pytest.raises(WorkOrderBlocked) as blocked:
            workorders.update_work_order(db, order, {"status": "open", "title": "Changed"}, force_status=True)
        assert blocked.value.requirements == (first, second)
        assert guards == [(Transition("closed", "open", True), None)]
        assert (order.status, order.title, order.priority, order.updated_at) == before
        monkeypatch.setattr(ext, "registered", lambda: (("northbrook", replace(base, panel=True, payload=lambda *_: [])),))
        with pytest.raises(TypeError, match="mapping"):
            payloads(db, [order])
        monkeypatch.setattr(ext, "registered", lambda: (("northbrook", replace(base, panel=True, payload=lambda *_: {})),))
        assert payloads(db, [order]) == {order.id: {base.key: {}}}

        def unavailable(*_):
            raise RuntimeError("guard could not load")

        monkeypatch.setattr(ext, "registered", lambda: (("northbrook", replace(base, guard=unavailable)),))
        with pytest.raises(RuntimeError, match="guard could not load"):
            check_guards(db, order, Transition("closed", "open", True))
        # No transition means no guard call.
        assert workorders.update_work_order(db, order, {"status": "closed"}).status == "closed"
        assert workorders.update_work_order(db, order, {"priority": "high"}).priority == "high"


def test_guard_value_error_fails_closed_at_http_boundary(extended, monkeypatch):
    from fastapi.testclient import TestClient
    from logentra_server import work_order_extensions as ext

    order = create(extended, status="closed")
    path = "/api/work-orders/" + order["id"]

    def broken_guard(_db, _order, _transition, _principal):
        raise ValueError("Northbrook guard could not load")

    extension = WorkOrderExtension("northbrook.check", "Check", "workorders.read", panel=False,
                                   guard=broken_guard)
    monkeypatch.setattr(ext, "registered", lambda: (("northbrook", extension),))
    client = TestClient(extended.app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000),
                        raise_server_exceptions=False)
    response = client.patch(path, json={"status": "open", "title": "Changed"})
    assert response.status_code == 500
    assert extended.get(path).json() == order


@pytest.mark.parametrize("change", [
    {"key": "bad"}, {"key": "another.check"}, {"permission": "unknown"},
    {"host": "equipment"}, {"title": " "}, {"guard": "invalid"}, {"panel": True},
])
def test_manifest_rejects_invalid_extensions(change):
    extension = WorkOrderExtension("northbrook.check", "Check", "workorders.read", panel=False)
    manifest = modules.ModuleManifest("northbrook", work_order_extensions=(extension,))
    modules._validate((manifest,))
    with pytest.raises(ValueError):
        modules._validate((replace(manifest, work_order_extensions=(replace(extension, **change),)),))


def test_manifest_rejects_duplicate_extension_keys():
    extension = WorkOrderExtension("northbrook.check", "Check", "workorders.read", panel=False)
    with pytest.raises(ValueError, match="Duplicate work order extension"):
        modules._validate((modules.ModuleManifest("northbrook", work_order_extensions=(extension,)),
                           modules.ModuleManifest("annex", work_order_extensions=(extension,))))


def test_work_type_migration_roundtrip(database_url, settings):
    from alembic import command
    from logentra_server.database import alembic_config, make_engine

    settings.database_url = database_url
    settings.role = "web"
    engine = make_engine(database_url)
    config = alembic_config(database_url, settings=settings)
    try:
        command.upgrade(config, "0018_notification_presets")
        with engine.begin() as conn:
            for source in ("manual", "pm", "auto_oor", "qr", "demo"):
                conn.execute(text("INSERT INTO work_orders "
                                  "(id, title, description, status, priority, created_at, updated_at, source) "
                                  "VALUES (:source, 'Inspect P-101', '', 'open', 'medium', '2026-01-01', '2026-01-01', :source)"),
                             {"source": source})
        command.upgrade(config, "0019_work_order_type")
        indexes = {idx["name"] for idx in inspect(engine).get_indexes("work_orders")}
        assert "ix_work_orders_type_status" in indexes
        with engine.connect() as conn:
            assert dict(conn.execute(text("SELECT source, work_type FROM work_orders")).all()) == {
                "pm": "preventive", "manual": "corrective", "auto_oor": "corrective", "qr": "corrective",
                "demo": "corrective",
            }
        command.downgrade(config, "0018_notification_presets")
        assert "work_type" not in {column["name"] for column in inspect(engine).get_columns("work_orders")}
        assert "ix_work_orders_type_status" not in {idx["name"] for idx in inspect(engine).get_indexes("work_orders")}
        with engine.connect() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM work_orders WHERE title = 'Inspect P-101'")).scalar() == 5
    finally:
        engine.dispose()



def test_model_schema_creates_corrective_orders_without_running_migrations(settings):
    from sqlalchemy.orm import Session
    from logentra_server.database import make_engine
    from logentra_server.models import Base

    engine = make_engine(settings.database_url)
    try:
        Base.metadata.create_all(engine)
        with modules.use_modules(settings), Session(engine) as db:
            order = workorders.create_work_order(db, {"title": "Inspect P-101"}, fire_webhooks=False)
            assert order.work_type == "corrective"
        assert "ix_work_orders_type_status" in {index["name"] for index in inspect(engine).get_indexes("work_orders")}
    finally:
        engine.dispose()
