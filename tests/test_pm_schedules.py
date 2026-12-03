import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from threading import Barrier, Event
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from logentra_server import modules, workorders
from logentra_server.app import create_app
from logentra_server.auth import ALL_PERMISSIONS, create_session
from logentra_server.config import Settings, load_settings
from logentra_server.database import migration_revisions, require_current_revision
from logentra_server.models import Equipment, Record, Role, Site, Template, User, WorkOrder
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
        nav, = client.get("/api/bootstrap").json()["modules"]
        assert (nav["name"], nav["label"], nav["permission"]) == ("pm_schedules", "PM schedules", "pm.read")
        assert migration_revisions(app.state.engine) == ({"pm_0001"}, {"pm_0001"})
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
        assert migration_revisions(client.app.state.engine) == ({"0012_reading_contract"}, {"0012_reading_contract"})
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
        assert order.source == "pm"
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
    monkeypatch.setattr(service, "log", logger)
    monkeypatch.setattr(workorders, "create_work_order", fail_first)
    assert service.generate(sessions, now=JAN_29) == 1
    logger.exception.assert_called_once_with("PM generation failed for plan %s", first["id"])
    with sessions() as db:
        order, = db.scalars(select(WorkOrder)).all()
        assert order.title.endswith(second["title"])
        occurrence, = db.scalars(select(Occurrence).where(Occurrence.plan_id == first["id"])).all()
        assert occurrence.status == "scheduled" and occurrence.work_order_id is None


def test_pm_worker_survives_unexpected_exception(monkeypatch):
    retried = Event()
    first_tick = Event()

    def generate(_sessions):
        if not first_tick.is_set():
            first_tick.set()
            raise RuntimeError("abort first tick")
        retried.set()

    logger = Mock()
    monkeypatch.setattr(job, "log", logger)
    monkeypatch.setattr(job, "generate", generate)
    worker = job.PMWorker(None, None, interval=0.01)
    worker.start()
    try:
        assert retried.wait(5)
        assert worker.thread.is_alive()
        logger.exception.assert_called_once_with("PM schedule generation failed")
    finally:
        worker.stop()
    assert not worker.thread.is_alive()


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
    plan, = client.get(PATH + "/plans").json()["plans"]
    assert (plan["title"], plan["equipment_tag"], plan["template_id"]) == (
        "Monthly pump inspection", "P-101", "tpl_pump",
    )
    assert plan["active"] and plan["due"]
    with client.app.state.SessionLocal.begin() as db:
        occurrence, = db.scalars(select(Occurrence)).all()
        assert occurrence.status == "scheduled"
        occurrence_id = occurrence.id
        context = modules.DemoContext(db, client.app.state.storage, "demo", None, ("eq_p101",))
        service.seed_demo(context)
    with client.app.state.SessionLocal() as db:
        assert list(db.scalars(select(Occurrence.id))) == [occurrence_id]
    assert client.get(PATH + "/plans").json()["plans"] == [plan]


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
                expect(page.get_by_role("table", name="PM calendar")).to_be_visible()
                page.get_by_role("button", name="Next month").click()
                expect(page.get_by_role("table", name="PM calendar")).to_be_visible()
                page.get_by_role("button", name="New plan").click()
                expect(page.get_by_role("button", name="Save plan")).to_be_visible()
            finally:
                chromium.close()
    finally:
        server.should_exit = True


def test_pm_guide_is_published_once():
    from pathlib import Path

    from scripts.build_guide import ROOT, Guide

    manifest, = modules.current()
    guide = Guide(ROOT, module_pages=manifest.guide_pages)
    output = guide.build()
    filename = Path("11-pm-schedules.html")
    assert output[filename] == (ROOT / "site/guide" / filename).read_bytes()
    assert b'href="11-pm-schedules.html"' in output[Path("index.html")]
    assert b'id="create-a-plan"' in output[filename]
    labels = manifest.assets_path.joinpath(manifest.script).read_text(encoding="utf-8")
    for label in ("PM schedules", "New plan", "Save plan", "Next due date", "Lead days", "Previous month"):
        assert label in labels and label in manifest.guide_pages[0].read_text(encoding="utf-8")
