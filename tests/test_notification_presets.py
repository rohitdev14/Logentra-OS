from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest
from sqlalchemy import inspect, text

from logentra_server import modules
from logentra_server.models import AuditLog, Role
from logentra_server.notifications import NotificationPreset, PresetRule, registry
from logentra_server.notifications.digest import tick
from logentra_server.notifications.inbox import CHANNEL_ID, InboxItem
from logentra_server.notifications.models import Channel, Rule
from logentra_server.notifications.types import _label, label
from logentra_server.utils import loads

from test_notification_digest import epoch
from test_notifications import BASE, channel, database_url as database_url, notices as notices, rule, user


PRESETS = BASE + "/presets"


def apply(client, key="inbox_basics", **body):
    response = client.post(f"{PRESETS}/{key}/apply", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_preview_matches_apply_preserves_manual_rules_and_audits(notices):
    site = notices.post("/api/sites", json={"name": "Northbrook Works", "areas": [{"name": "Pump House"}]}).json()
    location = {"site_id": site["id"], "area_id": site["areas"][0]["id"]}
    manual = rule(notices, CHANNEL_ID, "workorder.assigned", "dynamic", "assignee", **location)
    assert manual["preset_key"] is None
    preview = apply(notices, dry_run=True, **location)
    assert len(preview["created"]) == 3
    assert [row["reason"] for row in preview["skipped"]] == ["Already exists"]
    assert all(row["channel_id"] == CHANNEL_ID and row["preset_key"] == "inbox_basics"
               and all(row[key] == value for key, value in location.items()) for row in preview["created"])
    assert notices.get(BASE + "/rules").json()["total"] == 1
    applied = apply(notices, **location)
    assert applied == preview
    rules = notices.get(BASE + "/rules").json()["items"]
    tagged = [row for row in rules if row["preset_key"]]
    assert len(tagged) == 3
    assert all(notices.get(BASE + "/rules/" + row["id"]).json() == row for row in tagged)
    assert notices.patch(BASE + "/rules/" + tagged[0]["id"], json={"enabled": False}).json()["preset_key"]
    assert notices.patch(BASE + "/rules/" + manual["id"], json={"preset_key": "inbox_basics"}).status_code == 422
    repeated = apply(notices, **location)
    assert not repeated["created"] and {row["reason"] for row in repeated["skipped"]} == {"Already exists"}
    assert {item["key"]: item["rule_count"] for item in notices.get(PRESETS).json()}["inbox_basics"] == 3
    assert notices.delete(PRESETS + "/inbox_basics/rules").json() == {"removed": 3}
    assert notices.get(BASE + "/rules").json()["items"] == [manual]
    assert notices.post(PRESETS + "/unknown/apply", json={}).status_code == 404
    assert notices.delete(PRESETS + "/unknown/rules").status_code == 404
    with notices.app.state.SessionLocal() as db:
        audit = db.query(AuditLog).filter_by(entity_type="notification_preset", entity_id="inbox_basics").all()
        assert sorted((item.action, sorted(loads(item.detail).items())) for item in audit) == [
            ("apply", [("created", 0), ("skipped", 4)]),
            ("apply", [("created", 3), ("skipped", 1)]),
            ("remove", [("removed", 3)]),
        ]
        assert db.query(Channel).count() == 1


def test_slots_are_exact_and_filter_eligible_channels(notices):
    mail = channel(notices)["id"]
    inactive = channel(notices, name="Disabled relay", enabled=False)["id"]
    data = {item["key"]: item for item in notices.get(PRESETS).json()}
    assert set(data) == {"inbox_basics", "maintenance_email", "daily_summary", "plant_chat", "reliability_repeat_failures"}
    assert data["inbox_basics"]["slots"] == []
    assert {item["id"] for item in data["daily_summary"]["slots"][0]["channels"]} == {mail, CHANNEL_ID}
    assert "temporary-example-only" not in str(data)
    path = PRESETS + "/maintenance_email/apply"
    for payload in ({}, {"email": mail}, {"email": mail, "digest": "missing"},
                    {"email": CHANNEL_ID, "digest": mail}, {"email": inactive, "digest": mail},
                    {"email": mail, "digest": mail, "inbox": CHANNEL_ID}):
        response = notices.post(path, json={"channels": payload})
        assert response.status_code == 422
        assert response.json()["detail"] == "Choose an eligible channel for every preset slot"
    preview = apply(notices, "maintenance_email", channels={"email": mail, "digest": mail}, dry_run=True)
    assert [row["mode"] for row in preview["created"]] == ["immediate", "immediate", "digest", "digest"]
    assert notices.post(path, json={"channels": {"email": mail, "digest": mail}, "site_id": "missing"}).status_code == 400
    assert notices.post(path, json={"channels": {"email": mail, "digest": mail}, "secret": "example"}).status_code == 422


def test_plant_chat_uses_room_audience_and_the_type_throttle(notices):
    from test_notification_chat import room_channel

    room = room_channel(notices)["id"]
    email = channel(notices)["id"]
    assert notices.post(PRESETS + "/plant_chat/apply", json={"channels": {"room": email}}).status_code == 422
    result = apply(notices, "plant_chat", channels={"room": room})
    assert len(result["created"]) == 4
    assert all(row["channel_id"] == room and row["audience"] == "room" and row["target"] == "-"
               for row in result["created"])
    out_of_range = next(row for row in result["created"] if row["type_key"] == "out_of_range")
    assert out_of_range["throttle_seconds"] is None
    assert registry().types["out_of_range"].throttle_seconds == 3600


def test_missing_module_and_roles_are_skipped(notices, monkeypatch):
    enabled = tuple(manifest for manifest in modules.current() if manifest.name != "pm_schedules")
    monkeypatch.setattr(modules, "current", lambda: enabled)
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        db.query(Role).filter(Role.name.in_(("supervisor", "technician"))).delete(synchronize_session=False)
    result = apply(notices)
    assert {row["type_key"] for row in result["created"]} == {"workorder.assigned", "handover.escalated"}
    assert {row["type_key"] for row in result["skipped"]} == {"pm.due", "pm.overdue"}
    result = apply(notices, "daily_summary", channels={"digest": CHANNEL_ID})
    assert result["created"] == []
    assert [row["reason"] for row in result["skipped"]] == ["Role unavailable", "Role unavailable"]


def test_module_registration_and_shared_rule_checks(notices, monkeypatch):
    invalid = NotificationPreset("northbrook", "Northbrook", "Northbrook facts", "northbrook", (), (
        PresetRule("workorder.created", "dynamic", "assignee", "inbox"),
        PresetRule("digest.daily", "role", "supervisor", "inbox", "digest"),
    ))
    manifest = modules.ModuleManifest("northbrook", notification_presets=(invalid,))
    snapshot = (manifest,)
    monkeypatch.setattr(modules, "current", lambda: snapshot)
    assert registry().presets["northbrook"] is invalid
    response = notices.post(PRESETS + "/northbrook/apply", json={})
    assert response.status_code == 422
    assert response.json()["detail"] == "A daily summary cannot be held for a digest"
    assert notices.get(BASE + "/rules").json()["total"] == 0
    with pytest.raises(ValueError, match="Duplicate notification registration"):
        snapshot = (replace(manifest, notification_presets=(invalid, invalid)),)
        registry()


def test_racing_applies_create_one_rule_set(notices):
    barrier = Barrier(2)

    def run():
        barrier.wait(timeout=10)
        return len(apply(notices)["created"])

    with ThreadPoolExecutor(max_workers=2) as executor:
        jobs = [executor.submit(run) for _ in range(2)]
        assert sorted(job.result(timeout=15) for job in jobs) == [0, 4]


def test_presets_use_assignment_and_digest_engines(notices):
    operator = user(notices, "pump-tech")
    apply(notices)
    apply(notices, "daily_summary", channels={"digest": CHANNEL_ID})
    assigned = notices.post("/api/work-orders", json={"title": "Inspect P-101", "assignee_id": operator["id"]})
    assert assigned.status_code == 201, assigned.text
    factory = notices.app.state.SessionLocal
    with factory() as db:
        assert db.query(InboxItem).filter_by(user_id=operator["id"], type_key="workorder.assigned").count() == 1
        assert db.query(Rule).filter_by(preset_key="daily_summary", type_key="digest.daily", mode="immediate").count() == 2
    assert tick(factory, epoch("2026-03-08T08:00:00+00:00")) == 1
    with factory() as db:
        item = db.query(InboxItem).filter_by(user_id=operator["id"], type_key="digest.daily").one()
        assert item.title == "Logentra OS daily summary"
        assert "My open work orders" in item.body
    assert label is _label and label("P-101 private@northbrook.example") == "P-101 [contact removed]"


def test_preset_migration_roundtrip(database_url, settings):
    from alembic import command
    from logentra_server.app import create_app
    from logentra_server.database import alembic_config

    settings.database_url = database_url
    settings.role = "web"
    app = create_app(settings)
    engine = app.state.engine
    config = alembic_config(database_url, settings=settings)
    with app.state.SessionLocal.begin() as db:
        db.add(Rule(id="northbrook-rule", type_key="workorder.assigned", channel_id=CHANNEL_ID,
                    audience="dynamic", target="assignee", mode="immediate", preset_key="inbox_basics"))
    try:
        command.downgrade(config, "0017_notification_digest")
        assert not any(col["name"] == "preset_key" for col in inspect(engine).get_columns("notification_rules"))
        with engine.connect() as conn:
            assert conn.execute(text("SELECT type_key FROM notification_rules")).scalar_one() == "workorder.assigned"
    finally:
        command.upgrade(config, "0018_notification_presets")
    assert any(index["name"] == "ix_notification_rules_preset" for index in inspect(engine).get_indexes("notification_rules"))
    with app.state.SessionLocal() as db:
        assert db.get(Rule, "northbrook-rule").preset_key is None
