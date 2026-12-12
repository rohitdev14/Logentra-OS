import pytest
from sqlalchemy import event, inspect

from logentra_server import modules
from logentra_server.app import create_app
from logentra_server.models import AuditLog, WebhookDelivery, WorkOrder
from logentra_server.modules.reliability import failures
from logentra_server.modules.reliability.events import FailureRecorded
from logentra_server.modules.reliability.models import Failure, FailureCode
from logentra_server.utils import loads

from test_modules import browser, database_url as database_url
from test_reliability_codes import BASE, create as code


@pytest.fixture
def client(settings):
    settings.role = "web"
    with modules.use_modules(settings), browser(create_app(settings)) as session:
        yield session


def order(client, *, equipment=True, **fields):
    if equipment is True:
        response = client.post("/api/equipment", json={"tag": "P-101", "values": {"fld_category": "Pump"}})
        assert response.status_code == 201
        equipment = response.json()["id"]
    response = client.post("/api/work-orders", json={"title": "Inspect P-101",
                                                       "equipment_id": equipment or None, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def paths(row):
    core = "/api/work-orders/" + row["id"]
    return core, BASE + "/work-orders/" + row["id"]


def test_record_replace_defaults_and_reopen(client, monkeypatch):
    from logentra_server.modules.reliability import failures as service

    published = []
    monkeypatch.setattr(service, "get_bus", lambda: type("Bus", (), {"publish": lambda _, db, event: published.append(event)})())
    row = order(client)
    core, url = paths(row)
    leak = code(client, "LEAK", equipment_category="pump")
    initial = client.get(url).json()
    assert initial["failed_at_effective"] == row["created_at"] and initial["restored_at_effective"] is None
    assert initial["is_failure"] is None and initial["equipment_category"] == "Pump"
    assert client.put(url, json={"is_failure": False, "codes": {"problem": leak["id"]}}).status_code == 400
    assert client.put(url, json={"failed_at": "2026-01-02T00:00Z", "restored_at": "2026-01-01T00:00Z"}).status_code == 400
    body = {"is_failure": True, "codes": {"problem": leak["id"]}, "note": "Private fictional note"}
    saved = client.put(url, json=body)
    assert saved.status_code == 200, saved.text
    assert client.put(url, json=body).json() == saved.json()
    assert published == [FailureRecorded(row["id"], row["equipment_id"], row["created_at"], actor=published[0].actor)]
    code_url = BASE + "/codes/" + leak["id"]
    assert client.patch(code_url, json={"label": "Seal leak", "active": False}).status_code == 200
    assert client.delete(code_url).status_code == 409
    assert client.put(url, json=body).json()["codes"]["problem"]["label"] == "Seal leak"
    assert client.get(core).json()["extensions"]["reliability.failure"]["codes"]["problem"]["label"] == "Seal leak"
    assert "Private fictional note" not in client.get(core).text
    assert len(published) == 1
    done = client.patch(core, json={"status": "done"}).json()
    assert client.get(url).json()["restored_at_effective"] == done["completed_at"]
    assert client.patch(core, json={"status": "open"}).status_code == 200
    assert client.get(url).json()["restored_at_effective"] is None
    with client.app.state.SessionLocal() as db:
        assert db.query(Failure).count() == db.query(FailureCode).count() == 1
        audit, = db.query(AuditLog).filter_by(action="reliability_failure_saved").all()
        assert "Private fictional note" not in audit.detail


def test_codes_validation_and_object_lookup(client):
    row = order(client)
    _, url = paths(row)
    parent = code(client, "GROUP")
    code(client, "CHILD", parent_id=parent["id"])
    other = code(client, "OTHER", dimension_key="cause")
    inactive = code(client, "OLD", active=False)
    category = code(client, "MOTOR", equipment_category="Motor")
    for candidate in (parent, other, inactive, category):
        response = client.put(url, json={"is_failure": True, "codes": {"problem": candidate["id"]}})
        assert response.status_code == 400, response.text
    _, no_machine = paths(order(client, equipment=False))
    _, preventive = paths(order(client, equipment=row["equipment_id"], work_type="preventive"))
    assert client.put(no_machine, json={}).status_code == 400
    assert client.put(preventive, json={}).status_code == 400
    assert client.put(BASE + "/work-orders/missing", json={}).status_code == 404
    assert client.put(url, json={"is_failure": True, "failed_at": "2026-01-01T09:00:00+02:00"}).json()["failed_at"] == (
        "2026-01-01T07:00:00Z"
    )


def test_guard_and_webhook(client):
    row = order(client)
    core, url = paths(row)
    assert client.post("/api/webhooks", json={"url": "http://127.0.0.1:9/fictional",
                                             "events": ["workorder.closed"]}).status_code == 201
    assert client.patch(BASE + "/settings", json={"require_at": "done"}).status_code == 200
    response = client.patch(core, json={"status": "done", "title": "Do not change"})
    assert response.status_code == 409
    assert response.json() == {"detail": "This work order cannot move to done yet.", "requirements": [
        {"code": "reliability.failure_answer", "message": "Record whether the equipment stopped or lost its function",
         "panel": "reliability.failure"},
    ]}
    assert client.get(core).json()["title"] == row["title"]
    assert client.put(url, json={"is_failure": True}).status_code == 200
    blocked = client.patch(core, json={"status": "closed"})
    assert blocked.status_code == 409
    assert [item["code"] for item in blocked.json()["requirements"]] == ["reliability.code_problem"]
    problem = code(client, "LEAK")
    with client.app.state.SessionLocal.begin() as db:
        record = db.get(Failure, row["id"])
        record.restored_at = "2020-01-01T00:00:00Z"
    blocked = client.patch(core, json={"status": "done"})
    assert [item["code"] for item in blocked.json()["requirements"]] == [
        "reliability.code_problem", "reliability.restore_order",
    ]
    assert client.put(url, json={"is_failure": True, "codes": {"problem": problem["id"]},
                                 "note": "Private fictional note"}).status_code == 200
    assert client.patch(core, json={"status": "done"}).status_code == 200
    assert client.patch(BASE + "/dimensions/cause", json={"required": True}).status_code == 200
    assert client.patch(core, json={"status": "closed"}).status_code == 200
    with client.app.state.SessionLocal() as db:
        payload = loads(db.query(WebhookDelivery).one().payload)["work_order"]["extensions"]["reliability.failure"]
        assert payload["is_failure"] and "note" not in payload
    another = order(client, equipment=row["equipment_id"], status="done")
    assert client.patch(BASE + "/settings", json={"require_at": "closed"}).status_code == 200
    a_core, a_url = paths(another)
    assert client.patch(a_core, json={"status": "closed"}).status_code == 409
    assert client.put(a_url, json={"is_failure": False}).status_code == 200
    assert client.patch(a_core, json={"status": "closed"}).status_code == 200
    for values in ({"equipment": False}, {"equipment": row["equipment_id"], "work_type": "inspection"},
                   {"equipment": row["equipment_id"], "work_type": "preventive"}):
        other, _ = paths(order(client, **values))
        assert client.patch(other, json={"status": "closed"}).status_code == 200


def test_payload_batch_and_cascade(client):
    first = order(client)
    for _ in range(24):
        order(client, equipment=first["equipment_id"])
    item = code(client, "LEAK")
    core, url = paths(first)
    assert client.put(url, json={"is_failure": True, "codes": {"problem": item["id"]}}).status_code == 200
    with client.app.state.SessionLocal() as db:
        orders = db.query(WorkOrder).all()
        calls = []

        def count(*args):
            calls.append(args[2])

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", count)
        try:
            assert len(failures.payload(db, orders)) == 25
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert len(calls) == 3
    assert client.delete(core).status_code in (200, 204)
    with client.app.state.SessionLocal() as db:
        assert db.query(Failure).count() == db.query(FailureCode).count() == 0


def test_patch_housekeeping_and_setting_instants(client):
    item = code(client, "LAST", sort_order=9999)
    assert code(client, "APPEND")["sort_order"] == 9999
    for path in (BASE + "/dimensions/problem", BASE + "/codes/" + item["id"], BASE + "/settings"):
        assert client.patch(path, json={}).status_code == 422
    for bound in (-1, 10000):
        for path in (BASE + "/dimensions/problem", BASE + "/codes/" + item["id"]):
            assert client.patch(path, json={"sort_order": bound}).status_code == 422
        assert client.post(BASE + "/codes", json={"dimension_key": "problem", "code": "BOUND",
                                                  "label": "Pump", "sort_order": bound}).status_code == 422
    assert client.patch(BASE + "/settings", json={"unknown": "off"}).status_code == 422
    response = client.patch(BASE + "/settings", json={"tracking_start": "2026-01-01T12:00:00+03:00"})
    assert response.json()["tracking_start"] == "2026-01-01T09:00:00Z"
    with client.app.state.SessionLocal() as db:
        audit = db.query(AuditLog).filter_by(action="reliability_settings_updated").one()
        assert loads(audit.detail)["tracking_start"]["to"] == "2026-01-01T09:00:00Z"


def test_failure_migration_round_trip(database_url, settings):
    from alembic import command
    from logentra_server.database import alembic_config, make_engine

    settings.database_url = database_url
    settings.modules.enabled = ["reliability"]
    with modules.use_modules(settings):
        engine = make_engine(database_url)
        cfg = alembic_config(database_url, settings=settings)
        try:
            command.upgrade(cfg, "rel_0002_failure_records")
            assert {"rel_work_order_failures", "rel_failure_codes"} <= set(inspect(engine).get_table_names())
            command.downgrade(cfg, "rel_0001_failure_codes")
            tables = set(inspect(engine).get_table_names())
            assert "rel_work_order_failures" not in tables and "rel_failure_codes" not in tables
            assert {"rel_dimensions", "rel_codes", "rel_settings"} <= tables
            command.upgrade(cfg, "rel_0002_failure_records")
            assert inspect(engine).has_table("rel_failure_codes")
        finally:
            engine.dispose()


def test_access_permissions_and_scope(settings):
    settings.role = "web"
    settings.auth_mode = "users"
    settings.bootstrap_admin_username = "admin"
    settings.bootstrap_admin_password = "northbrook-pass"
    with modules.use_modules(settings), browser(create_app(settings)) as client:
        def sign_in(name):
            client.headers.pop("Authorization", None)
            response = client.post("/api/auth/login", json={"username": name, "password": "northbrook-pass"})
            assert response.status_code == 200, response.text
            client.headers["Authorization"] = "Bearer " + response.json()["token"]

        sign_in("admin")
        site = client.post("/api/sites", json={"name": "Northbrook Works"}).json()["id"]
        machine = client.post("/api/equipment", json={"tag": "P-101", "site_id": site}).json()["id"]
        visible = order(client, equipment=machine)
        foreign = order(client)
        role = client.post("/api/roles", json={"name": "reader", "permissions": [
            "workorders.read", "reliability.read", "reliability.record",
        ]}).json()["id"]
        read_only = client.post("/api/roles", json={"name": "report-reader", "permissions": [
            "reliability.read",
        ]}).json()["id"]
        for name, data in (
            ("supervisor", {"role": "supervisor"}), ("technician", {"role": "technician"}),
            ("viewer", {"role": "viewer"}), ("ingest", {"role": "ingest"}),
            ("scoped", {"role": "technician", "site_id": site}), ("reader", {"role_id": role}),
            ("report-reader", {"role_id": read_only}),
        ):
            assert client.post("/api/users", json={"username": name, "password": "northbrook-pass", **data}).status_code == 201
        core, url = paths(visible)
        for name in ("supervisor", "technician", "scoped"):
            sign_in(name)
            assert client.get(url).status_code == 200
            assert client.put(url, json={"is_failure": False}).status_code == 200
            assert client.get(BASE + "/settings").status_code == 200
            assert client.patch(BASE + "/settings", json={"repeat_failure_count": 5}).status_code == 403
            assert client.patch(BASE + "/settings", json={"require_at": "done"}).status_code == 403
        assert client.get(paths(foreign)[1]).status_code == 404
        assert client.put(paths(foreign)[1], json={"is_failure": False}).status_code == 404
        sign_in("reader")
        assert client.get(url).status_code == 200
        assert client.put(url, json={"is_failure": False}).status_code == 403
        sign_in("report-reader")
        assert client.get(url).status_code == 403
        assert client.get(BASE + "/metrics").status_code == 200
        for name in ("viewer", "ingest"):
            sign_in(name)
            assert client.get(url).status_code == 403
            assert client.get(BASE + "/metrics").status_code == 403
            bootstrap = client.get("/api/bootstrap")
            if name == "ingest":
                assert bootstrap.status_code == 403
            else:
                assert bootstrap.json()["workOrderPanels"] == []
        sign_in("viewer")
        assert "extensions" not in client.get(core).json()


def test_module_removal_requires_reenable(settings):
    from alembic.util.exc import CommandError
    from logentra_server.database import MigrationRequired, require_current_revision, run_migrations

    settings.modules.enabled = ["reliability"]
    with modules.use_modules(settings):
        app = create_app(settings)
    engine = app.state.engine
    try:
        settings.modules.enabled = []
        with modules.use_modules(settings):
            with pytest.raises(MigrationRequired):
                require_current_revision(engine, settings=settings)
            with pytest.raises(CommandError, match="Can't locate revision"):
                run_migrations(engine, settings=settings)
        settings.modules.enabled = ["reliability"]
        with modules.use_modules(settings):
            require_current_revision(engine, settings=settings)
    finally:
        engine.dispose()


def test_done_without_completion_has_no_effective_restore(client):
    row = order(client, status="done")
    with client.app.state.SessionLocal.begin() as db:
        db.get(WorkOrder, row["id"]).completed_at = None
    assert client.put(paths(row)[1], json={"is_failure": True}).status_code == 200
    assert client.get(paths(row)[1]).json()["restored_at_effective"] is None


def test_retain_saved_code_in_inactive_dimension(client):
    row = order(client)
    cause = code(client, "WEAR", dimension_key="cause")
    other = code(client, "MISALIGN", dimension_key="cause")
    _, url = paths(row)
    payload = {"is_failure": True, "codes": {"cause": cause["id"]}}
    assert client.put(url, json=payload).status_code == 200
    assert client.patch(BASE + "/dimensions/cause", json={"active": False}).status_code == 200
    assert client.put(url, json={**payload, "note": "Fictional follow-up"}).status_code == 200
    assert client.put(url, json={**payload, "codes": {"cause": other["id"]}}).status_code == 400
    second = order(client, equipment=row["equipment_id"])
    assert client.put(paths(second)[1], json=payload).status_code == 400
