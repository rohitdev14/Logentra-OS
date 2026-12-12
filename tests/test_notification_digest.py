from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from threading import Barrier

import pytest
from sqlalchemy import inspect, text

from logentra_server import modules
from logentra_server.models import Equipment, WorkOrder
from logentra_server.notifications import DigestSection, notify, registry
from logentra_server.notifications import digest, outbox
from logentra_server.notifications.inbox import CHANNEL_ID, InboxItem
from logentra_server.notifications.models import Delivery, Preference

from test_notifications import BASE, channel, database_url as database_url, notices as notices, rows, rule, user


def epoch(value):
    return datetime.fromisoformat(value).timestamp()


BEFORE = epoch("2026-03-08T06:55:00+00:00")


@pytest.fixture
def clock(monkeypatch):
    current = [BEFORE]

    class Clock:
        @staticmethod
        def time():
            return current[0]

        monotonic = time

    monkeypatch.setattr(outbox, "time", Clock())
    monkeypatch.setattr(outbox, "_room_last_send", {})
    return current


def stage(db, key="workorder.created", **changes):
    draft = registry().types[key].sample()
    return notify(db, key, replace(draft, **changes))


def test_hold_compile_inbox_precedence_and_audit(notices, clock):
    operator = user(notices, "pump-tech")
    uid = operator["id"]
    assert notices.get(BASE + "/digest").json() == {"time": "07:00", "last_run": None}
    for invalid in ("7:00", "24:00", "07:60", "07:00\n"):
        assert notices.put(BASE + "/digest", json={"time": invalid}).status_code == 422
    rule(notices, CHANNEL_ID, "out_of_range", "user", uid, mode="digest")
    rule(notices, CHANNEL_ID, "handover.escalated", "user", uid, mode="digest")
    no_email = user(notices, "no-email", email=False)
    ordinary = channel(notices)["id"]
    rule(notices, ordinary, "workorder.created", "user", no_email["id"], mode="digest")
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        assert stage(db, "out_of_range", severity="warning") == 1
        assert stage(db, "out_of_range", severity="warning") == 0
        assert stage(db, "workorder.created") == 1
        assert stage(db, "handover.escalated") == 1
    due = epoch("2026-03-08T07:00:00+00:00")
    with factory() as db:
        held = db.query(Delivery).filter_by(state="held").all()
        assert len(held) == 2 and all(row.digest_slot == due and row.available_at is None for row in held)
        assert next(row for row in held if row.channel_id == CHANNEL_ID).suppressed_count == 1
        assert db.query(InboxItem).count() == 1
    assert notices.get("/api/integrations/health").json()["notifications"]["held"] == 2
    assert notices.put(BASE + "/digest", json={"time": "08:30"}).status_code == 200
    assert "08:30" not in notices.get("/api/audit", params={"entity_type": "notification_digest"}).text
    assert digest.tick(factory, due - 1) == 0
    assert digest.tick(factory, due) == 2
    assert digest.tick(factory, due) == 0
    with factory() as db:
        summary = db.query(InboxItem).filter_by(type_key="digest.daily").one()
        assert "Logentra OS daily summary: 1 update" == summary.title
        assert "Reading out of range (1)" in summary.body
        assert db.query(Delivery).filter_by(state="digested").count() == 2
        assert db.query(Delivery).filter_by(type_key="digest.daily", state="skipped").one().user_id == no_email["id"]
    assert notices.get(BASE + "/digest").json() == {"time": "08:30", "last_run": due}
    assert notices.get("/api/integrations/health").json()["notifications"]["digest_last_run"] == due


def test_slots_use_wall_time_including_dst_and_new_settings(notices, clock):
    ny = notices.post("/api/sites", json={"name": "Northbrook Works", "timezone": "America/New_York"}).json()
    sg = notices.post("/api/sites", json={"name": "Northbrook Annex", "timezone": "Asia/Singapore"}).json()
    db_factory = notices.app.state.SessionLocal
    with db_factory() as db:
        assert digest.slot_for(db, ny["id"], epoch("2026-03-07T06:55:00+00:00")) == epoch("2026-03-07T12:00:00+00:00")
        assert digest.slot_for(db, ny["id"], BEFORE) == epoch("2026-03-08T11:00:00+00:00")
        assert digest.slot_for(db, sg["id"], BEFORE) == epoch("2026-03-08T23:00:00+00:00")
        db.info["timezone"] = "Asia/Singapore"
        assert digest.slot_for(db, None, BEFORE) == epoch("2026-03-08T23:00:00+00:00")
    assert notices.put(BASE + "/digest", json={"time": "02:30"}).status_code == 200
    with db_factory() as db:
        assert digest.slot_for(db, ny["id"], BEFORE) == epoch("2026-03-08T07:30:00+00:00")
    assert notices.put(BASE + "/digest", json={"time": "01:30"}).status_code == 200
    fold = epoch("2026-11-01T03:00:00+00:00")
    with db_factory() as db:
        assert digest.slot_for(db, ny["id"], fold) == epoch("2026-11-01T05:30:00+00:00")


def test_time_change_does_not_emit_two_summaries_on_same_day(notices, clock):
    operator = user(notices, "pump-tech")
    rule(notices, CHANNEL_ID, "workorder.created", "user", operator["id"], mode="digest")
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        assert stage(db) == 1
    clock[0] = epoch("2026-03-08T07:00:00+00:00")
    assert digest.tick(factory, clock[0]) == 1
    assert notices.put(BASE + "/digest", json={"time": "08:00"}).status_code == 200
    with factory.begin() as db:
        assert stage(db) == 1
    clock[0] += 3600
    assert digest.tick(factory, clock[0]) == 1
    assert digest.tick(factory, clock[0]) == 0
    with factory() as db:
        assert db.query(InboxItem).count() == 1
        assert db.query(Delivery).filter_by(state="held").one().digest_slot == clock[0] + 86400
    assert digest.tick(factory, clock[0] + 86400) == 1


def test_catchup_compiles_once_with_racing_workers_and_caps_facts(notices, clock):
    operator = user(notices, "pump-tech")
    rule(notices, CHANNEL_ID, "*", "user", operator["id"], mode="digest")
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        for i in range(101):
            assert stage(db, facts=(f"P-101 inspection {i}",), dedupe_key=f"northbrook-{i}") == 1
        clock[0] += 86400
        assert stage(db, "workorder.closed", severity="warning", facts=("Pump House",)) == 1
    barrier = Barrier(2)

    def run():
        barrier.wait(timeout=10)
        return digest.tick(factory, clock[0] + 3600)

    with ThreadPoolExecutor(max_workers=2) as executor:
        jobs = [executor.submit(run) for _ in range(2)]
        assert sorted(job.result(timeout=15) for job in jobs) == [0, 1]
    with factory() as db:
        entry = db.query(InboxItem).one()
        assert entry.body.splitlines()[:2] == ["Work order closed (1)", "Pump House"]
        assert entry.body.count("P-101 inspection") == 5
        assert "and 96 more" in entry.body
        assert "102 updates" in entry.title
        assert db.query(Delivery).filter_by(state="digested").count() == 102


def test_snapshot_without_hold_requires_subscription_and_scope(notices, clock):
    site = notices.post("/api/sites", json={"name": "Northbrook Works",
                                          "areas": [{"name": "Pump House"}, {"name": "Workshop"}]}).json()
    in_scope = {"site_id": site["id"], "area_id": site["areas"][0]["id"]}
    outside = dict(in_scope, area_id=site["areas"][1]["id"])
    operator = user(notices, "pump-tech", **in_scope)
    empty = user(notices, "empty-tech", **in_scope)
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        db.add_all(WorkOrder(id=f"northbrook-{i}", title="Inspect P-101", status="open",
                             created_at="2026-01-01", updated_at="2026-01-01",
                             assignee_id=operator["id"], priority=priority, **location)
                   for i, (priority, location) in enumerate((("high", in_scope), ("urgent", outside))))
    now = BEFORE + 3600
    assert digest.tick(factory, now) == 0
    rule(notices, CHANNEL_ID, "digest.daily", "user", operator["id"])
    rule(notices, CHANNEL_ID, "digest.daily", "user", empty["id"])
    assert digest.tick(factory, now) == 1
    assert digest.tick(factory, now) == 0
    with factory() as db:
        summary = db.query(InboxItem).one()
        assert summary.title == "Northbrook Works daily summary"
        assert summary.user_id == operator["id"] and summary.site_id == site["id"]
        assert "My open work orders\nOpen: 1\nHighest priority: high" in summary.body
        assert "urgent" not in summary.body


def test_room_digest_reuses_pacing_and_dispatch_retry(notices, clock, monkeypatch):
    from test_notification_chat import room_channel

    room = room_channel(notices)["id"]
    site = notices.post("/api/sites", json={"name": "Northbrook Works", "timezone": "America/New_York"}).json()
    rule(notices, room, "workorder.created", "room", "-", mode="digest", site_id=site["id"])
    rule(notices, room, "workorder.closed", "room", "-")
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        assert stage(db, site_id=site["id"]) == 1
        assert stage(db, "workorder.closed") == 1
        assert db.query(Delivery).filter_by(state="held").one().digest_slot == epoch("2026-03-08T11:00:00+00:00")
    calls = []

    def send(_transport, _config, _secret, target, message, _settings):
        calls.append((target, message))
        if message.type_key == "digest.daily":
            raise OSError("temporary")

    monkeypatch.setattr(outbox, "send_notification", send)
    settings = notices.app.state.settings
    clock[0] = epoch("2026-03-08T11:00:00+00:00")
    assert outbox.dispatch_one(factory, settings)
    assert digest.tick(factory, clock[0]) == 1
    assert not outbox.dispatch_one(factory, settings)
    clock[0] += 1
    assert outbox.dispatch_one(factory, settings)
    assert calls[-1][0] == f"room:{room}"
    assert calls[-1][1].type_key == "digest.daily" and "Equipment: P-101" in calls[-1][1].facts
    summary = next(row for row in rows(notices) if row["type_key"] == "digest.daily")
    assert summary["state"] == "pending" and summary["attempts"] == 1


def test_user_digest_pref_is_additive_and_optout_wins(settings, clock):
    from fastapi.testclient import TestClient
    from logentra_server.app import create_app

    settings.role = "web"
    settings.auth_mode = "users"
    settings.bootstrap_admin_username = "northbrook-admin"
    settings.bootstrap_admin_password = "northbrook-pass"
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        def sign_in(username):
            response = client.post("/api/auth/login", json={"username": username, "password": "northbrook-pass"})
            assert response.status_code == 200, response.text
            client.headers["Authorization"] = "Bearer " + response.json()["token"]

        sign_in("northbrook-admin")
        operator = client.post("/api/users", json={"username": "pump-tech", "role": "technician",
                               "password": "northbrook-pass"}).json()
        rule(client, CHANNEL_ID, "workorder.created", "user", operator["id"])
        rule(client, CHANNEL_ID, "handover.escalated", "user", operator["id"])
        sign_in("pump-tech")
        assert client.get(BASE + "/digest").status_code == 403
        prefs = BASE + "/prefs"
        key = "workorder.created"
        assert client.put(prefs, json={"disabled": [], "digest": ["handover.escalated"]}).status_code == 422
        assert client.put(prefs, json={"disabled": [], "digest": [key]}).status_code == 200
        changed = client.put(prefs, json={"disabled": [key]}).json()
        assert next(item for item in changed if item["key"] == key)["digest"]
        with app.state.SessionLocal.begin() as db:
            assert stage(db) == 0
            assert stage(db, "handover.escalated") == 1
        assert client.put(prefs, json={"disabled": []}).status_code == 200
        with app.state.SessionLocal.begin() as db:
            assert stage(db) == 1
            assert db.query(Delivery).filter_by(state="held").one().type_key == key


def test_sections_register_and_duplicates_fail(monkeypatch):
    custom = DigestSection("example.section", "Northbrook", "equipment.read", lambda *_: ["P-101"])
    manifest = modules.ModuleManifest("northbrook", digest_sections=(custom,))
    monkeypatch.setattr(modules, "current", lambda: (manifest,))
    assert registry().sections[custom.key] is custom
    assert "pm.overdue" not in registry().sections
    duplicate = replace(manifest, digest_sections=(custom, custom))
    monkeypatch.setattr(modules, "current", lambda: (duplicate,))
    with pytest.raises(ValueError, match="Duplicate notification registration"):
        registry()


def test_digest_migration_roundtrip(database_url, settings):
    from alembic import command
    from logentra_server.app import create_app
    from logentra_server.database import alembic_config
    from logentra_server.models import Role, User

    settings.database_url = database_url
    settings.role = "web"
    app = create_app(settings)
    engine = app.state.engine
    config = alembic_config(database_url, settings=settings)
    with app.state.SessionLocal.begin() as db:
        db.add(Delivery(id="ntf_northbrook", type_key="out_of_range", target="", subject="P-101",
                        body="", html="", dedupe_key="", created_at=0, state="dead", digest_slot=123))
        role_id = db.query(Role.id).filter_by(name="technician").scalar()
        db.add(User(id="northbrook", username="northbrook", password_hash="example", role_id=role_id,
                    created_at="2026-01-01", updated_at="2026-01-01"))
        db.flush()
        db.add(Preference(user_id="northbrook", type_key="out_of_range", disabled=1, mode="digest"))
    try:
        command.downgrade(config, "0016_notification_chat")
        assert "digest_slot" not in {col["name"] for col in inspect(engine).get_columns("notification_deliveries")}
        with engine.connect() as conn:
            assert conn.execute(text("SELECT subject FROM notification_deliveries")).scalar_one() == "P-101"
            assert conn.execute(text("SELECT disabled FROM notification_prefs")).scalar_one() == 1
    finally:
        command.upgrade(config, "0018_notification_presets")
    with app.state.SessionLocal() as db:
        assert db.get(Preference, ("northbrook", "out_of_range")).mode is None
        assert db.get(Delivery, "ntf_northbrook").digest_slot is None


def test_pm_sections_reuse_site_local_badge(notices):
    from logentra_server.modules.pm_schedules.models import Occurrence, Plan

    site = notices.post("/api/sites", json={"name": "Northbrook Works", "timezone": "America/New_York",
                                          "areas": [{"name": "Pump House"}, {"name": "Workshop"}]}).json()
    now = epoch("2026-03-05T04:30:00+00:00")
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        for i, (area, due) in enumerate(zip(site["areas"], ("2026-03-04T05:00:00Z", "2026-03-04T03:00:00Z"))):
            eqid = f"northbrook-equipment-{i}"
            db.add(Equipment(id=eqid, tag=f"P-10{i + 1}", site_id=site["id"], area_id=area["id"],
                             created_at="2026-01-01", updated_at="2026-01-01"))
            plan = Plan(id=f"northbrook-plan-{i}", equipment_id=eqid, title="Inspect P-101", instructions="",
                        priority="medium", interval_count=1, interval_unit="week", recurrence="fixed", lead_days=0,
                        next_due_at=due, anchor_local="2026-03-04T00:00:00", active=1,
                        created_at="2026-01-01", updated_at="2026-01-01")
            db.add(plan)
            db.flush()
            db.add(Occurrence(id=f"northbrook-occurrence-{i}", plan_id=plan.id, due_at=due, status="open"))
        db.flush()
        recipient = digest.Recipient(None, site["id"], site["areas"][0]["id"])
        assert registry().sections["pm.due_this_week"].build(db, recipient, now) == ["Calendar plans due: 1"]
        assert registry().sections["pm.overdue"].build(db, recipient, now) == []
        assert registry().sections["pm.overdue"].build(db, replace(recipient, area_id=None), now) == [
            "Calendar plans overdue: 1",
        ]



def test_digest_samples_only_show_declared_facts(notices):
    import re
    from logentra_server.notifications import Draft, render
    from logentra_server.notifications.chat import _body, google_payload, slack_payload, teams_payload, webhook_payload

    with notices.app.state.SessionLocal() as db:
        for definition in registry().types.values():
            sample = replace(definition.sample(), facts=(*definition.sample().facts,
                             "Contact private@northbrook.example or +1 (555) 010-0200"))
            message = render(db, sample)
            facts, severity = digest._group_facts([
                Delivery(id="ntf_northbrook", type_key=definition.key, meta=digest.metadata(message), created_at=BEFORE),
            ])
            summary = render(db, Draft("Northbrook Works daily summary", tuple(facts), "digest", severity=severity))
            bodies = [summary.body, summary.html, "\n".join(summary.facts)]
            bodies += [_body(formatter, summary).decode() for formatter in
                       (slack_payload, teams_payload, google_payload, webhook_payload)]
            for body in bodies:
                assert "P-101" in body and "private@" not in body
                assert not re.search(r"(?<!\w)\+?\d(?:[ .()-]*\d){9}(?!\w)", body)



def test_held_items_survive_digest_permission_loss(notices, clock):
    from logentra_server.models import Role

    operator = user(notices, "pump-tech")
    rule(notices, CHANNEL_ID, "workorder.created", "user", operator["id"], mode="digest")
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        assert stage(db) == 1
        role = db.get(Role, operator["role_id"])
        original = role.permissions
        role.permissions = '["workorders.read"]'
        held = db.query(Delivery).filter_by(state="held").one()
        slot = held.digest_slot
    assert digest.tick(factory, slot) == 0
    with factory.begin() as db:
        held = db.query(Delivery).one()
        assert (held.state, held.digest_slot, held.claim_token, held.finished_at) == ("held", slot, None, None)
        db.get(Role, operator["role_id"]).permissions = original
    assert digest.tick(factory, slot) == 1
    with factory() as db:
        assert db.query(InboxItem).one().title == "Logentra OS daily summary: 1 update"


def test_deactivated_recipient_finishes_held_delivery(notices, clock):
    from logentra_server.models import User

    operator = user(notices, "former-pump-tech")
    rule(notices, CHANNEL_ID, "workorder.created", "user", operator["id"], mode="digest")
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        assert stage(db) == 1
        db.get(User, operator["id"]).is_active = 0
    due = epoch("2026-03-08T07:00:00Z")
    assert digest.tick(factory, due) == 1
    assert digest.tick(factory, due + 3600) == 0
    with factory() as db:
        delivery = db.query(Delivery).one()
        assert (delivery.state, delivery.finished_at, delivery.error) == ("skipped", due, "Recipient is inactive")
        assert db.query(InboxItem).count() == 0
