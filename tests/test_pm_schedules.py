import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from threading import Barrier
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from logentra_server import modules, workorders
from logentra_server import service as core_service
from logentra_server.app import create_app
from logentra_server.auth import ALL_PERMISSIONS, create_session
from logentra_server.config import Settings, load_settings
from logentra_server.database import migration_revisions, require_current_revision
from logentra_server.models import Equipment, OutboundWebhook, Parameter, Reading, Record, Role, Site, Template, User, WebhookDelivery, WorkOrder
from logentra_server.modules.pm_schedules import job, schedule, service
from logentra_server.modules.pm_schedules.models import Occurrence, Plan
from test_modules import browser
from test_modules import database_url as database_url

PATH = "/api/pm_schedules"
JAN_29 = datetime(2026, 1, 29, 16, tzinfo=UTC)
BASE_PLAN = {
    "equipment_id": "eq_p101", "title": "Inspect pump", "instructions": "Check the coupling guard",
    "interval_count": 1, "interval_unit": "month", "recurrence": "fixed",
    "lead_days": 3, "next_due_at": "2026-01-31", "priority": "high",
}


def seed_equipment(app):
    with app.state.SessionLocal.begin() as db:
        now = schedule.utc_text(JAN_29)
        db.add_all([
            Site(id="north", name="Northbrook Works", timezone="America/New_York", created_at=now),
            Site(id="south", name="South Annex", timezone="Asia/Singapore", created_at=now),
        ])
        db.flush()
        db.add_all([
            Equipment(id="eq_p101", tag="P-101", site_id="north", created_at=now, updated_at=now),
            Equipment(id="eq_p102", tag="P-102", site_id="south", created_at=now, updated_at=now),
        ])


def create_plan(client, *, headers=None, **changes):
    response = client.post(PATH + "/plans", json={**BASE_PLAN, **changes}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def plan_path(plan):
    return PATH + "/plans/" + plan["id"]


def get_calendar(client, start, end, headers=None):
    response = client.get(PATH + "/calendar", params={"from": start, "to": end}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["occurrences"]


@pytest.fixture(autouse=True)
def reset_modules():
    with modules.use_modules(Settings()):
        yield


@pytest.fixture
def pm_app(settings):
    settings.role = "web"
    app = create_app(settings)
    seed_equipment(app)
    return app


def test_default_and_explicit_off(settings, tmp_path, monkeypatch):
    app = create_app(settings)
    with browser(app) as client:
        assert client.get(PATH + "/plans").json() == {"plans": []}
        modules = {row["view"]: row for row in client.get("/api/bootstrap").json()["modules"]}
        nav = next(row for row in modules.values() if row["name"] == "pm_schedules")
        assert modules["spares.parts"]["permission"] == "spares.read"
        assert modules["spares.setup"]["permission"] == "spares.manage"
        reliability = modules["reliability.codes"]
        assert modules["reliability.summary"]["permission"] == "reliability.read"
        assert (reliability["name"], reliability["label"], reliability["permission"]) == (
            "reliability", "Failure codes", "reliability.manage",
        )
        assert (nav["name"], nav["label"], nav["permission"]) == ("pm_schedules", "PM schedules", "pm.read")
        from alembic.script import ScriptDirectory
        from logentra_server.database import alembic_config

        heads = {"pm_0003_overdue_notice", "rel_0002_failure_records", "spares_0002_stock_ledger"}
        assert set(ScriptDirectory.from_config(alembic_config(settings=settings)).get_heads()) == {
            "0019_work_order_type", *heads,
        }
        assert migration_revisions(app.state.engine) == (heads, heads)
        require_current_revision(app.state.engine)
    config = tmp_path / "pm.yaml"
    config.write_text("modules:\n  enabled: [pm_schedules]\n", encoding="utf-8")
    monkeypatch.setenv("LOGENTRA_MODULES", "")
    assert load_settings(config).modules.enabled == []

    settings.database_url = f"sqlite:///{tmp_path / 'core.db'}"
    settings.modules.enabled = []
    with browser(create_app(settings)) as client:
        assert client.get(PATH + "/plans").status_code == 404
        assert client.get("/api/bootstrap").json()["modules"] == []
        assert client.post("/api/demo").status_code == 200
        assert not inspect(client.app.state.engine).has_table("pm_plans")
        assert {"pm.due", "pm.overdue"}.isdisjoint({item["key"] for item in client.get("/api/notifications/types").json()})
        assert migration_revisions(client.app.state.engine) == ({"0019_work_order_type"}, {"0019_work_order_type"})
        assert set(client.get("/api/auth/permissions").json()["permissions"]) == ALL_PERMISSIONS
        role = client.post("/api/roles", json={"name": "local", "permissions": ["equipment.read", "pm.read"]})
        assert role.status_code == 201
        assert role.json()["permissions"] == ["equipment.read"]


def test_crud_validation_and_local_calendar(pm_app, monkeypatch):
    monkeypatch.setattr(service, "clock", lambda: JAN_29)
    with browser(pm_app) as client:
        for change in ({"title": ""}, {"interval_count": 0}, {"interval_unit": "year"}, {"recurrence": "unknown"},
                       {"next_due_at": "not a date"}, {"lead_days": -1}):
            assert client.post(PATH + "/plans", json={**BASE_PLAN, **change}).status_code == 422
        plan = create_plan(client)
        assert plan["equipment_tag"] == "P-101"
        assert plan["next_due_at"] == "2026-01-31T05:00:00Z"
        assert plan["due"] and not plan["overdue"]
        assert client.get(PATH + "/plans", params={"due": "true"}).json()["plans"] == [plan]
        assert client.get(PATH + "/plans", params={"equipment_id": "eq_p102"}).json()["plans"] == []
        after = client.patch(plan_path(plan), json={"title": "Inspect coupling", "next_due_at": "2026-02-15"})
        assert after.status_code == 200, after.text
        assert after.json()["title"] == "Inspect coupling"
        assert get_calendar(client, "2026-01-01", "2026-02-01") == []
        scheduled, = get_calendar(client, "2026-02-15", "2026-02-16")
        assert (scheduled["due_date"], scheduled["status"], scheduled["due"]) == ("2026-02-15", "scheduled", False)
        assert client.patch(plan_path(plan), json={"title": None}).status_code == 422
        assert client.patch(plan_path(plan), json={"active": False}).json()["active"] is False
        assert get_calendar(client, "2026-02-01", "2026-03-01") == []
        assert client.get(PATH + "/plans", params={"active": "true"}).json()["plans"] == []
        assert client.delete(plan_path(plan)).status_code == 204
        assert client.get(plan_path(plan)).status_code == 404


def test_roles_scoping_and_custom_permissions(settings):
    settings.role = "web"
    settings.auth_mode = "users"
    app = create_app(settings)
    seed_equipment(app)
    with app.state.SessionLocal.begin() as db:
        roles = {row.name: row.id for row in db.scalars(select(Role))}
        now = schedule.utc_text(JAN_29)
        headers = {}
        for role in ("admin", "supervisor", "technician", "viewer", "ingest"):
            scoped = role in {"supervisor", "technician"}
            db.add(User(id=role, username=role, password_hash="unused", role_id=roles[role],
                        site_id="north" if scoped else None, created_at=now, updated_at=now))
            db.flush()
            token, _ = create_session(db, role)
            headers[role] = {"Authorization": f"Bearer {token}"}

    with browser(app) as client:
        admin = headers["admin"]
        north = create_plan(client, headers=headers["supervisor"])
        south = create_plan(client, headers=admin, equipment_id="eq_p102")
        assert client.post(PATH + "/plans", headers=headers["supervisor"],
                           json={**BASE_PLAN, "equipment_id": "eq_p102"}).status_code == 404
        assert client.get(plan_path(south), headers=headers["supervisor"]).status_code == 404
        assert client.patch(plan_path(south), headers=headers["supervisor"], json={"active": False}).status_code == 404
        tech = headers["technician"]
        assert [row["id"] for row in client.get(PATH + "/plans", headers=tech).json()["plans"]] == [north["id"]]
        assert [row["plan_id"] for row in get_calendar(client, "2026-01-01", "2026-02-01", tech)] == [north["id"]]
        assert client.post(PATH + "/plans", headers=tech, json=BASE_PLAN).status_code == 403
        for role in ("viewer", "ingest"):
            assert client.get(PATH + "/plans", headers=headers[role]).status_code == 403
            assert client.post(PATH + "/plans", headers=headers[role], json=BASE_PLAN).status_code == 403

        response = client.post("/api/roles", headers=admin, json={"name": "planner", "permissions": ["pm.read"]})
        assert response.status_code == 201, response.text
        role = response.json()
        assert role["permissions"] == ["pm.read"]
        response = client.patch("/api/roles/" + role["id"], headers=admin, json={"permissions": ["pm.read", "pm.write"]})
        assert response.json()["permissions"] == ["pm.read", "pm.write"]
        response = client.post("/api/users", headers=admin,
                               json={"username": "planner", "password": "fictional-passphrase", "role_id": role["id"]})
        assert response.status_code == 201, response.text
        with app.state.SessionLocal.begin() as db:
            token, _ = create_session(db, response.json()["id"])
        custom = {"Authorization": f"Bearer {token}"}
        assert client.get(PATH + "/plans", headers=custom).status_code == 200
        client.patch("/api/roles/" + role["id"], headers=admin, json={"permissions": ["equipment.read"]})
        assert client.get(PATH + "/plans", headers=custom).status_code == 403


def test_fixed_concurrent_generation_and_constraints(database_url, settings, monkeypatch):
    settings.database_url = database_url
    settings.role = "web"
    app = create_app(settings)
    seed_equipment(app)
    sessions = app.state.SessionLocal
    monkeypatch.setattr(service, "clock", lambda: JAN_29)
    with browser(app) as client:
        plan = create_plan(client)
        ready = Barrier(2)

        def generate():
            ready.wait(timeout=10)
            return service.generate(sessions, now=JAN_29)

        with ThreadPoolExecutor(max_workers=2) as pool:
            runs = [pool.submit(generate) for _ in range(2)]
            assert sorted(run.result(timeout=20) for run in runs) == [0, 1]
        assert service.generate(sessions, now=JAN_29) == 0
        assert client.delete(plan_path(plan)).status_code == 409
        with sessions() as db:
            original = db.scalar(select(Occurrence).where(Occurrence.status == "open"))
            order = db.scalar(select(WorkOrder).where(WorkOrder.source == "pm"))
            assert original.work_order_id == order.id
            assert order.due_at == "2026-01-31T05:00:00Z"
            assert order.equipment_id == "eq_p101"
            assert plan["id"] in order.description and "Check the coupling guard" in order.description
            assert order.priority == "high"
            with pytest.raises(IntegrityError), db.begin_nested():
                db.add(Occurrence(id="duplicate", plan_id=plan["id"], due_at=original.due_at, status="scheduled"))
                db.flush()
        occurrence, = get_calendar(client, "2026-01-31", "2026-02-01")
        assert not occurrence["due"] and not occurrence["overdue"]
        monkeypatch.setattr(service, "clock", lambda: datetime(2026, 2, 1, 15, tzinfo=UTC))
        occurrence, = get_calendar(client, "2026-01-31", "2026-02-01")
        assert occurrence["due"] and occurrence["overdue"]
        assert client.get(plan_path(plan)).json()["overdue"]
        close(sessions, occurrence["work_order_id"], "2026-02-05T15:00:00Z", monkeypatch)
        assert client.get(plan_path(plan)).json()["next_due_at"] == "2026-02-28T05:00:00Z"
        assert not client.get(plan_path(plan)).json()["overdue"]


def close(sessions, work_order_id, timestamp, monkeypatch):
    monkeypatch.setattr(workorders, "utcnow_iso", lambda: timestamp)
    with sessions() as db:
        order = db.get(WorkOrder, work_order_id)
        workorders.update_work_order(db, order, {"status": "closed"}, force_status=True)


def test_floating_close_and_other_work_orders(pm_app, monkeypatch):
    sessions = pm_app.state.SessionLocal
    with browser(pm_app) as client:
        plan = create_plan(client, recurrence="floating")
        assert service.generate(sessions, now=JAN_29) == 1
        assert service.generate(sessions, now=datetime(2026, 2, 12, tzinfo=UTC)) == 0
        assert client.get(plan_path(plan)).json()["next_due_at"] == "2026-01-31T05:00:00Z"
        with sessions() as db:
            manual = workorders.create_work_order(db, {"title": "Manual pump inspection"}).id
            pm_id = db.scalar(select(Occurrence.work_order_id).where(Occurrence.plan_id == plan["id"]))
        close(sessions, manual, "2026-02-04T16:15:00Z", monkeypatch)
        assert client.get(plan_path(plan)).json()["next_due_at"] == "2026-01-31T05:00:00Z"
        close(sessions, pm_id, "2026-02-04T16:15:00Z", monkeypatch)
        assert client.get(plan_path(plan)).json()["next_due_at"] == "2026-03-04T16:15:00Z"
        occurrence, = get_calendar(client, "2026-01-31", "2026-02-01")
        assert occurrence["status"] == "done" and not occurrence["overdue"]
        assert client.delete(plan_path(plan)).status_code == 204


def test_generation_rolls_back_order_and_keeps_original_schedule(pm_app, monkeypatch):
    sessions = pm_app.state.SessionLocal
    now = schedule.utc_text(JAN_29)
    with sessions.begin() as db:
        db.add(Template(id="tpl_pump", name="Pump inspection", created_at=now, updated_at=now))
    with browser(pm_app) as client:
        plan = create_plan(client, template_id="tpl_pump")
        create = workorders.create_work_order

        def fail_after_create(db, *args, **kwargs):
            create(db, *args, **kwargs)
            raise RuntimeError("abort generation")

        with monkeypatch.context() as patch:
            patch.setattr(workorders, "create_work_order", fail_after_create)
            assert service.generate(sessions, now=JAN_29) == 0
        with sessions() as db:
            original, = db.scalars(select(Occurrence)).all()
            assert original.status == "scheduled" and original.work_order_id is None
            assert db.scalars(select(WorkOrder)).first() is None
            assert db.get(Plan, plan["id"]).next_due_at == plan["next_due_at"]
        assert service.generate(sessions, now=JAN_29) == 1
        with sessions() as db:
            order, = db.scalars(select(WorkOrder)).all()
            assert "Template: Pump inspection" in order.description
            assert db.scalars(select(Record)).first() is None


def test_fixed_backlog_opens_only_latest_slot(pm_app):
    sessions = pm_app.state.SessionLocal
    with browser(pm_app) as client:
        plan = create_plan(client, interval_unit="day", lead_days=0, next_due_at="2025-06-01")
        assert service.generate(sessions, now=JAN_29) == 1
        assert service.generate(sessions, now=JAN_29) == 0
        assert client.get(plan_path(plan)).json()["next_due_at"] == "2026-01-30T05:00:00Z"

    with sessions() as db:
        rows = db.scalars(select(Occurrence).order_by(Occurrence.due_at)).all()
        skipped = rows[:-2]
        start, last = date(2025, 6, 1), date(2026, 1, 29)
        assert [row.due_at[:10] for row in skipped] == [
            (start + timedelta(days=days)).isoformat() for days in range((last - start).days)
        ]
        assert all(row.status == "skipped" and row.work_order_id is None for row in skipped)
        latest, future = rows[-2:]
        order, = db.scalars(select(WorkOrder)).all()
        assert (latest.due_at, latest.status, latest.work_order_id) == ("2026-01-29T05:00:00Z", "open", order.id)
        assert order.source == "pm" and order.work_type == "preventive"
        assert (future.status, future.work_order_id) == ("scheduled", None)


def test_fixed_catch_up_preserves_linked_occurrences(pm_app):
    sessions = pm_app.state.SessionLocal
    with browser(pm_app) as client:
        plan = create_plan(client, interval_unit="day", lead_days=0, next_due_at="2026-01-26")
    with sessions.begin() as db:
        original = db.scalar(select(Occurrence).where(Occurrence.plan_id == plan["id"]))
        open_order = workorders.create_work_order(db, {"title": "Inspect coupling guard"}, source="pm", commit=False)
        original.status, original.work_order_id = "open", open_order.id
        closed_order = workorders.create_work_order(
            db, {"title": "Inspect seal", "status": "closed"}, source="pm", commit=False,
        )
        db.add(Occurrence(id="pmo_closed", plan_id=plan["id"], due_at="2026-01-27T05:00:00Z",
                          status="done", work_order_id=closed_order.id))
        expected = [(original.id, "open", open_order.id), ("pmo_closed", "done", closed_order.id)]
    assert service.generate(sessions, now=JAN_29) == 1
    with sessions() as db:
        rows = db.scalars(select(Occurrence).order_by(Occurrence.due_at)).all()
        assert [(row.id, row.status, row.work_order_id) for row in rows[:2]] == expected
        assert [row.status for row in rows[2:]] == ["skipped", "open", "scheduled"]


@pytest.mark.parametrize("occupied", [False, True])
def test_floating_early_close_advances_to_available_slot(pm_app, monkeypatch, occupied):
    sessions = pm_app.state.SessionLocal
    with browser(pm_app) as client:
        plan = create_plan(client, recurrence="floating", interval_count=1, interval_unit="week",
                           lead_days=30, next_due_at="2026-02-25")
        assert service.generate(sessions, now=JAN_29) == 1
        with sessions.begin() as db:
            occurrence = db.scalar(select(Occurrence).where(Occurrence.plan_id == plan["id"]))
            first_order_id = occurrence.work_order_id
            if occupied:
                db.add_all([
                    Occurrence(id="pmo_done", plan_id=plan["id"], due_at="2026-02-06T05:00:00Z", status="done"),
                    Occurrence(id="pmo_skipped", plan_id=plan["id"], due_at="2026-02-13T05:00:00Z", status="skipped"),
                ])
        close(sessions, first_order_id, "2026-01-30T05:00:00Z", monkeypatch)
        next_due = "2026-02-20T05:00:00Z" if occupied else "2026-02-06T05:00:00Z"
        assert client.get(plan_path(plan)).json()["next_due_at"] == next_due
        assert service.generate(sessions, now=datetime(2026, 1, 30, 16, tzinfo=UTC)) == 1
        with sessions() as db:
            order, = db.scalars(select(WorkOrder).where(WorkOrder.id != first_order_id)).all()
            assert order.source == "pm" and order.due_at == next_due


@pytest.mark.parametrize("recurrence", ["fixed", "floating"])
def test_generate_replaces_deleted_work_order_on_same_occurrence(pm_app, recurrence):
    sessions = pm_app.state.SessionLocal
    with browser(pm_app) as client:
        plan = create_plan(client, recurrence=recurrence)
        assert service.generate(sessions, now=JAN_29) == 1
        with sessions.begin() as db:
            occurrence = db.scalar(select(Occurrence).where(Occurrence.status == "open"))
            occurrence_id, old_order_id, due_at = occurrence.id, occurrence.work_order_id, occurrence.due_at
            db.delete(db.get(WorkOrder, old_order_id))
        with sessions() as db:
            assert db.get(Occurrence, occurrence_id).work_order_id is None
        assert service.generate(sessions, now=JAN_29) == 1
        assert service.generate(sessions, now=JAN_29) == 0
        with sessions() as db:
            occurrence = db.get(Occurrence, occurrence_id)
            order, = db.scalars(select(WorkOrder)).all()
            assert (occurrence.plan_id, occurrence.due_at, occurrence.status) == (plan["id"], due_at, "open")
            assert occurrence.work_order_id == order.id != old_order_id
            assert order.due_at == due_at and order.source == "pm"


def test_generation_continues_after_one_plan_fails(pm_app, monkeypatch):
    sessions = pm_app.state.SessionLocal
    with browser(pm_app) as client:
        first, second = sorted(
            [create_plan(client, title="Inspect pump"), create_plan(client, title="Inspect coupling")],
            key=lambda plan: plan["id"],
        )
    create = workorders.create_work_order

    def fail_first(db, data, **kwargs):
        if data["title"].endswith(first["title"]):
            raise RuntimeError("abort first plan")
        return create(db, data, **kwargs)

    logger = Mock()
    module_logging = Mock()
    module_logging.getLogger.return_value = logger
    monkeypatch.setattr(service, "logging", module_logging)
    monkeypatch.setattr(workorders, "create_work_order", fail_first)
    assert service.generate(sessions, now=JAN_29) == 1
    logger.exception.assert_called_once_with("PM generation failed for plan %s", first["id"])
    with sessions() as db:
        order, = db.scalars(select(WorkOrder)).all()
        assert order.title.endswith(second["title"])
        occurrence, = db.scalars(select(Occurrence).where(Occurrence.plan_id == first["id"])).all()
        assert occurrence.status == "scheduled" and occurrence.work_order_id is None


def test_pm_worker_isolates_generation_and_overdue_failures(monkeypatch):
    logger = Mock()
    module_logging = Mock()
    module_logging.getLogger.return_value = logger
    monkeypatch.setattr(job, "logging", module_logging)
    generate = Mock(side_effect=[RuntimeError("abort generation"), None])
    overdue = Mock(side_effect=[RuntimeError("abort overdue check"), None])
    monkeypatch.setattr(job, "generate", generate)
    monkeypatch.setattr(job, "notify_overdue", overdue)
    worker = job.PMWorker(None, Settings())
    worker.stop_event.wait = Mock(side_effect=[False, False, True])
    worker.run()
    assert generate.call_count == overdue.call_count == 2
    assert [call.args for call in logger.exception.call_args_list] == [
        ("PM schedule generation failed",), ("PM overdue notification check failed",),
    ]


def test_month_anchor_and_dst():
    zone = ZoneInfo("America/New_York")
    assert schedule.parse_due("2026-03-08T02:30", zone)[0] == "2026-03-08T07:30:00Z"
    assert schedule.parse_due("2026-11-01T01:30", zone)[0] == "2026-11-01T05:30:00Z"
    plan = Plan(next_due_at="2026-02-28T05:00:00Z", anchor_local="2026-01-31T00:00:00",
                interval_count=1, interval_unit="month")
    assert schedule.next_fixed(plan, zone) == "2026-03-31T04:00:00Z"


def test_repeatable_demo(client):
    response = client.post("/api/demo")
    assert response.status_code == 200, response.text
    plans = client.get(PATH + "/plans").json()["plans"]
    plan, hours = sorted(plans, key=lambda row: row["trigger"])
    assert (plan["title"], plan["equipment_tag"], plan["template_id"]) == (
        "Monthly pump inspection", "P-101", "tpl_pump",
    )
    assert plan["active"] and plan["due"]
    assert hours["equipment_tag"] == "P-101" and hours["meter_parameter"] == "run_hours"
    assert hours["meter_current"] == 3920 and hours["meter_interval"] == 250 and not hours["due"]
    with client.app.state.SessionLocal.begin() as db:
        occurrence, = db.scalars(select(Occurrence)).all()
        assert occurrence.status == "scheduled"
        assert db.scalar(select(WorkOrder.id).where(WorkOrder.source == "pm")) is None
        values = db.scalars(select(Reading.value).where(Reading.parameter_key == "run_hours").order_by(Reading.ts)).all()
        assert values == list(range(3800, 3921, 6))
        occurrence_id = occurrence.id
        context = modules.DemoContext(db, client.app.state.storage, "demo", None, ("eq_p101",))
        service.seed_demo(context)
    with client.app.state.SessionLocal() as db:
        assert list(db.scalars(select(Occurrence.id))) == [occurrence_id]
    assert client.get(PATH + "/plans").json()["plans"] == plans


def test_pm_page(tmp_path, unused_tcp_port):
    if os.getenv("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")
    from playwright.sync_api import expect, sync_playwright
    from test_ui import _start_server

    server = _start_server(tmp_path / "pm-browser.db", unused_tcp_port)
    try:
        with sync_playwright() as playwright:
            chromium = playwright.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"))
            try:
                page = chromium.new_page()
                page.goto(f"http://127.0.0.1:{unused_tcp_port}/")
                button = page.get_by_role("button", name="Load fictional demo", exact=True)
                button.click()
                expect(page.get_by_role("button", name="Reload fictional demo", exact=True)).to_be_visible(timeout=20000)
                page.get_by_role("button", name="PM schedules", exact=True).click()
                expect(page.get_by_role("button", name="Monthly pump inspection", exact=True)).to_be_visible()
                expect(page.get_by_text("3,920 / 3,995 h")).to_be_visible()
                expect(page.get_by_role("button", name="Print", exact=True)).to_be_visible()
                expect(page.get_by_role("table", name="PM calendar")).to_be_visible()
                page.get_by_role("button", name="Next month").click()
                expect(page.get_by_role("table", name="PM calendar")).to_be_visible()
                page.get_by_role("button", name="New plan").click()
                expect(page.get_by_role("button", name="Save plan")).to_be_visible()
                page.get_by_label("Trigger").select_option("meter")
                page.get_by_label("Equipment", exact=True).select_option("eq_p101")
                page.get_by_label("Meter parameter").select_option("run_hours")
                page.get_by_label("Title", exact=True).fill("Check the pump by meter")
                page.get_by_label("Meter interval").fill("200")
                page.get_by_label("Next due reading").fill("4200")
                page.get_by_role("button", name="Save plan").click()
                expect(page.get_by_role("heading", name="Check the pump by meter")).to_be_visible()
                page.evaluate("window.print = () => { window.printed = true; }")
                page.get_by_role("button", name="Print", exact=True).click()
                assert page.evaluate("window.printed")
            finally:
                chromium.close()
    finally:
        server.should_exit = True


def test_pm_guide_is_published_once():
    from pathlib import Path

    from scripts.build_guide import ROOT, Guide

    manifest = next(item for item in modules.current() if item.name == "pm_schedules")
    guide = Guide(ROOT, module_pages=manifest.guide_pages)
    output = guide.build()
    filename = Path("11-pm-schedules.html")
    assert output[filename] == (ROOT / "site/guide" / filename).read_bytes()
    assert b'href="11-pm-schedules.html"' in output[Path("index.html")]
    assert b'id="create-a-plan"' in output[filename]
    labels = manifest.assets_path.joinpath(manifest.script).read_text(encoding="utf-8")
    guide_labels = re.findall(r"`([^`]+)`", manifest.guide_pages[0].read_text(encoding="utf-8"))
    assert guide_labels and all(label in labels for label in guide_labels)


METER_PLAN = {
    "equipment_id": "eq_p101", "title": "Inspect pump by run hours", "trigger": "meter",
    "meter_parameter": "run_hours", "meter_interval": 100, "meter_next_due": 500, "meter_lead": 20,
}


def ensure_meter_point(app):
    with app.state.SessionLocal.begin() as db:
        db.add(Parameter(id="run_hours_p101", equipment_id="eq_p101", key="run_hours", label="Run hours", unit="h"))


def add_meter_plan(client, **changes):
    response = client.post(PATH + "/plans", json={**METER_PLAN, **changes})
    assert response.status_code == 201, response.text
    return response.json()


def sample(value, seconds, *, quality="good", parameter="run_hours", equipment="eq_p101"):
    return {"equipment_id": equipment, "parameter": parameter, "value": value, "quality": quality,
            "ts": f"2026-01-29T16:00:{seconds:02}Z", "id": f"rd_{equipment}_{parameter}_{seconds}"}


def ingest(app, *readings, fire_webhooks=True):
    with app.state.SessionLocal() as db:
        return core_service.ingest_readings(db, list(readings), fire_webhooks=fire_webhooks)


def test_meter_migration_batch_and_close(database_url, settings, monkeypatch):
    from alembic import command
    from sqlalchemy import text

    from logentra_server.database import alembic_config, make_engine

    settings.database_url = database_url
    settings.role = "web"
    command.upgrade(alembic_config(database_url, settings=settings), "pm_0001")
    engine = make_engine(database_url)
    try:
        with engine.begin() as db:
            db.execute(text("""
                INSERT INTO pm_plans (id, title, instructions, priority, interval_count, interval_unit,
                    recurrence, lead_days, next_due_at, anchor_local, active, created_at, updated_at)
                VALUES ('legacy', 'Inspect pump', '', 'medium', 1, 'month', 'fixed', 0,
                    '2026-02-01T00:00:00Z', '2026-02-01T00:00:00', 0, '2026-01-01', '2026-01-01')
            """))
            db.execute(text("""
                INSERT INTO pm_occurrences (id, plan_id, due_at, status)
                VALUES ('legacy_slot', 'legacy', '2026-02-01T00:00:00Z', 'scheduled')
            """))
    finally:
        engine.dispose()
    app = create_app(settings)
    seed_equipment(app)
    ensure_meter_point(app)
    sessions = app.state.SessionLocal
    require_current_revision(app.state.engine)
    with sessions() as db:
        assert db.get(Plan, "legacy").trigger == "calendar"
        assert db.get(Occurrence, "legacy_slot").due_meter is None
    with browser(app) as client:
        plan = add_meter_plan(client)
        assert plan["next_due_local"] is None and plan["meter_current"] is None
        assert service.generate(sessions, now=JAN_29) == 0
        crossing = sample(490, 2, quality="uncertain")
        ingest(app, sample(675, 3), crossing, sample(1000, 1, quality="bad"),
               sample(900, 4, equipment="eq_p102"))
        ingest(app, sample(700, 5, quality="substituted"), sample(1000, 6, quality="bad"))
        progress = client.get(plan_path(plan)).json()
        assert (progress["meter_current"], progress["meter_unit"], progress["due"], progress["overdue"]) == (700, "h", True, True)
        with sessions() as db:
            row, = db.scalars(select(Occurrence).where(Occurrence.plan_id == plan["id"])).all()
            order, = db.scalars(select(WorkOrder).where(WorkOrder.source == "pm")).all()
            order_id = order.id
            assert (row.due_meter, row.due_at, row.work_order_id) == (500, crossing["ts"], order_id)
            assert order.parameter_key == "run_hours" and order.linked_reading_id == crossing["id"]
            with pytest.raises(IntegrityError), db.begin_nested():
                db.add(Occurrence(id="pmo_duplicate", plan_id=plan["id"], due_at="2026-01-30T00:00:00Z",
                                  due_meter=500, status="done"))
                db.flush()
        close(sessions, order_id, "2026-02-04T15:00:00Z", monkeypatch)
        after = client.get(plan_path(plan)).json()
        assert after["meter_next_due"] == 800 and after["meter_last"] == 700
        assert not after["due"] and not after["overdue"]



def test_plan_sort_uses_pending_meter_due_then_calendar_due(pm_app):
    ensure_meter_point(pm_app)
    with browser(pm_app) as client:
        calendar = create_plan(client)
        meter = add_meter_plan(client)
        # A pending meter occurrence has a timestamp, although its plan has no calendar due date.
        ingest(pm_app, sample(490, 1))
        rows = client.get(PATH + "/plans").json()["plans"]
        assert [row["id"] for row in rows] == [meter["id"], calendar["id"]]

def test_meter_respects_open_occurrence_with_a_link(pm_app):
    ensure_meter_point(pm_app)
    with browser(pm_app) as client:
        plan = add_meter_plan(client)
        ingest(pm_app, sample(490, 1))
        with pm_app.state.SessionLocal.begin() as db:
            order, = db.scalars(select(WorkOrder)).all()
            order.status = "closed"
        assert client.patch(plan_path(plan), json={"meter_next_due": 750}).status_code == 200
        ingest(pm_app, sample(800, 2))
        with pm_app.state.SessionLocal() as db:
            row, = db.scalars(select(Occurrence)).all()
            assert row.status == "open" and row.due_meter == 500
            assert len(db.scalars(select(WorkOrder)).all()) == 1


@pytest.mark.parametrize("rollover", [None, 1000])
def test_meter_drop_reset_or_rollover(pm_app, rollover):
    ensure_meter_point(pm_app)
    ingest(pm_app, sample(950, 0))
    with browser(pm_app) as client:
        plan = add_meter_plan(client, meter_next_due=1020, meter_lead=0, meter_rollover=rollover)
        ingest(pm_app, sample(30, 1))
        after = client.get(plan_path(plan)).json()
        if rollover:
            assert after["meter_last"] == after["meter_current"] == 1030
            assert after["meter_next_due"] == 1020
        else:
            assert after["meter_last"] == after["meter_current"] == 30
            assert after["meter_next_due"] == 100 and not after["due"]
        with pm_app.state.SessionLocal() as db:
            orders = db.scalars(select(WorkOrder).where(WorkOrder.source == "pm")).all()
            assert len(orders) == bool(rollover)


def test_meter_quiet_ingest_and_regeneration(pm_app):
    from test_notifications import channel, rows, rule, user

    ensure_meter_point(pm_app)
    sessions = pm_app.state.SessionLocal
    with sessions.begin() as db:
        db.add(OutboundWebhook(id="pm_hook", url="https://example.invalid/pump", events='["workorder.created"]',
                               created_at="2026-01-29T16:00:00Z"))
    with browser(pm_app) as client:
        operator = user(client, "quiet-operator", site_id="north")
        cid = channel(client)["id"]
        for key in ("pm.due", "workorder.assigned"):
            rule(client, cid, key, "dynamic", "assignee")
        plan = add_meter_plan(client, assignee_id=operator["id"])
        reading = sample(480, 1)
        ingest(pm_app, reading, fire_webhooks=False)
        ingest(pm_app, reading, fire_webhooks=False)
        assert not rows(client)
        response = client.get(plan_path(plan)).json()
        assert response["due"] and not response["overdue"]
        with sessions.begin() as db:
            assert db.scalar(select(WebhookDelivery)) is None
            occurrence, = db.scalars(select(Occurrence)).all()
            occurrence_id, old_id = occurrence.id, occurrence.work_order_id
            db.delete(db.get(WorkOrder, old_id))
        assert service.generate(sessions, now=JAN_29) == 1
        assert service.generate(sessions, now=JAN_29) == 0
        assert not rows(client, type_key="pm.due")
        with sessions() as db:
            row, = db.scalars(select(Occurrence)).all()
            order, = db.scalars(select(WorkOrder)).all()
            assert row.id == occurrence_id and row.due_meter == 500 and row.work_order_id != old_id
            assert order.id == row.work_order_id and order.source == "pm" and order.linked_reading_id == reading["id"]


def test_concurrent_meter_ingests_cannot_duplicate(database_url, settings):
    settings.database_url = database_url
    settings.role = "web"
    app = create_app(settings)
    seed_equipment(app)
    ensure_meter_point(app)
    with browser(app) as client:
        add_meter_plan(client)
        start = Barrier(2)

        def cross(seconds):
            start.wait(timeout=10)
            ingest(app, sample(490 + seconds, seconds))

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(cross, number) for number in (1, 2)]
            for future in jobs:
                future.result(timeout=20)
        with app.state.SessionLocal() as db:
            row, = db.scalars(select(Occurrence)).all()
            order, = db.scalars(select(WorkOrder)).all()
            assert row.work_order_id == order.id and order.source == "pm"


def test_meter_api_excludes_calendar_fields_and_validates_parameter(pm_app):
    ensure_meter_point(pm_app)
    with browser(pm_app) as client:
        assert client.get(PATH + "/options").json()["parameters"] == [{
            "id": "run_hours_p101", "key": "run_hours", "unit": "h", "label": "Run hours", "equipment_id": "eq_p101",
        }]
        for invalid in ({"recurrence": "fixed"}, {"meter_interval": 0}, {"meter_lead": -1}, {"meter_rollover": 0}):
            assert client.post(PATH + "/plans", json={**METER_PLAN, **invalid}).status_code == 422
        assert client.post(PATH + "/plans", json={**METER_PLAN, "meter_parameter": "missing"}).status_code == 404
        plan = add_meter_plan(client)
        assert client.patch(plan_path(plan), json={"lead_days": 2}).status_code == 422
        assert client.patch(plan_path(plan), json={"meter_parameter": "missing"}).status_code == 404
        assert client.patch(plan_path(plan), json={"meter_interval": 250}).json()["meter_interval"] == 250
        assert client.post(PATH + "/plans", json={**BASE_PLAN, "meter_interval": 2}).status_code == 422


def test_meter_ingest_without_module(settings):
    settings.modules.enabled = []
    settings.role = "web"
    app = create_app(settings)
    seed_equipment(app)
    ensure_meter_point(app)
    with browser(app):
        assert ingest(app, sample(500, 1))["added"] == 1
        with app.state.SessionLocal() as db:
            assert not inspect(app.state.engine).has_table("pm_plans")
            assert db.scalar(select(WorkOrder)) is None


def test_pm_due_notifies_assignee_once_for_calendar_and_meter(pm_app):
    from test_notifications import channel, rows, rule, user

    ensure_meter_point(pm_app)
    with browser(pm_app) as client:
        operator = user(client, "pump-operator", site_id="north")
        cid = channel(client)["id"]
        rule(client, cid, "workorder.assigned", "dynamic", "assignee")
        rule(client, cid, "pm.due", "dynamic", "assignee")
        fixed = create_plan(client, assignee_id=operator["id"], title="Fixed pump inspection")
        create_plan(client, assignee_id=operator["id"], recurrence="floating", title="Floating pump inspection")
        add_meter_plan(client, assignee_id=operator["id"])
        sessions = pm_app.state.SessionLocal
        assert service.generate(sessions, now=JAN_29) == 2
        assert service.generate(sessions, now=JAN_29) == 0
        ingest(pm_app, sample(490, 1), sample(600, 2))
        assert len(rows(client, type_key="workorder.assigned")) == 3
        notices = rows(client, type_key="pm.due")
        assert len(notices) == 3 and {row["user_id"] for row in notices} == {operator["id"]}
        with sessions.begin() as db:
            occurrence = db.query(Occurrence).filter_by(plan_id=fixed["id"], status="open").one()
            occurrence.work_order_id = None
        assert service.generate(sessions, now=JAN_29) == 1
        assert len(rows(client, type_key="pm.due")) == 3


def test_overdue_sweep_claims_once_after_site_local_midnight(database_url, settings):
    from test_notifications import channel, rows, rule, user

    settings.database_url = database_url
    settings.role = "web"
    app = create_app(settings)
    seed_equipment(app)
    ensure_meter_point(app)
    sessions = app.state.SessionLocal
    with browser(app) as client:
        cid = channel(client)["id"]
        north = user(client, "pump-supervisor", role="supervisor", site_id="north")
        user(client, "annex-supervisor", role="supervisor", site_id="south")
        rule(client, cid, "pm.overdue", "dynamic", "escalation_role")
        plan = create_plan(client, next_due_at="2026-01-29", lead_days=0, title="Inspect pump")
        done = create_plan(client, next_due_at="2026-01-29", lead_days=0, title="Done pump activity")
        closed = create_plan(client, next_due_at="2026-01-29", lead_days=0, title="Closed pump activity")
        add_meter_plan(client)
        assert service.generate(sessions, now=JAN_29) == 3
        ingest(app, sample(490, 1))
        with sessions.begin() as db:
            for item, status in ((done, "done"), (closed, "closed")):
                occurrence = db.query(Occurrence).filter_by(plan_id=item["id"], status="open").one()
                db.get(WorkOrder, occurrence.work_order_id).status = status
        early = datetime(2026, 1, 30, 2, tzinfo=UTC)
        late = datetime(2026, 1, 30, 6, tzinfo=UTC)
        with sessions() as db:
            row = db.get(Plan, plan["id"])
            occurrence = db.query(Occurrence).filter_by(plan_id=row.id, status="open").one()
            assert not service.flags(db, row, occurrence.due_at, early)["overdue"]
            assert service.flags(db, row, occurrence.due_at, late)["overdue"]
        assert service.notify_overdue(sessions, early) == 0
        app.state.settings.demo_mode = True
        assert service.notify_overdue(sessions, late) == 0
        app.state.settings.demo_mode = False
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(lambda _: service.notify_overdue(sessions, late), range(2))) == [0, 1]
        assert service.notify_overdue(sessions, late + timedelta(days=1)) == 0
        delivery, = rows(client, type_key="pm.overdue")
        assert delivery["user_id"] == north["id"]
        with sessions() as db:
            from logentra_server.notifications.models import Delivery

            message = db.get(Delivery, delivery["id"])
            assert "Due date: 2026-01-29" in message.body and "P-101" in message.body


def test_overdue_migration_backfill_is_silent_and_reversible(database_url, settings):
    from alembic import command
    from logentra_server.database import alembic_config
    from test_notifications import channel, rows, rule, user

    settings.database_url = database_url
    settings.role = "web"
    app = create_app(settings)
    seed_equipment(app)
    sessions = app.state.SessionLocal
    with browser(app) as client:
        cid = channel(client)["id"]
        supervisor = user(client, "pump-supervisor", role="supervisor")
        rule(client, cid, "pm.overdue", "user", supervisor["id"])
        plan = create_plan(client, next_due_at="2026-01-29", lead_days=0)
        assert service.generate(sessions, now=JAN_29) == 1
        config = alembic_config(database_url, settings=settings)
        command.downgrade(config, "pm_0002")
        assert "overdue_notified_at" not in {c["name"] for c in inspect(app.state.engine).get_columns("pm_occurrences")}
        command.upgrade(config, "pm_0003_overdue_notice")
        with sessions() as db:
            occurrence = db.query(Occurrence).filter_by(plan_id=plan["id"], status="open").one()
            assert occurrence.overdue_notified_at is not None
        assert service.notify_overdue(sessions) == 0
        assert not rows(client, type_key="pm.overdue")
