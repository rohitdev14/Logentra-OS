from dataclasses import replace
from pathlib import Path
import smtplib
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from logentra_server import modules
from logentra_server.app import create_app
from logentra_server.bus import get_bus
from logentra_server.domain_events import ReadingOutOfRange, ReadingsRecorded, WorkOrderCreated
from logentra_server.models import Equipment, Reading, Setting, WorkOrder
from logentra_server.notifications import Draft, notify, registry, render
from logentra_server.notifications.models import Channel, Delivery, Preference
from logentra_server.notifications.outbox import dispatch_one, purge
from test_modules import database_url as database_url


BASE = "/api/notifications"


@pytest.fixture
def notices(settings):
    settings.role = "web"
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        yield client


def channel(client, **extra):
    response = client.post(BASE + "/channels", json={
        "name": "Northbrook email", "kind": "email", "secret": "temporary-example-only",
        "config": {"host": "relay.northbrook.example", "from_address": "logbook@northbrook.example"}, **extra,
    })
    assert response.status_code == 201, response.text
    return response.json()


def user(client, name, *, role="technician", email=True, **location):
    response = client.post("/api/users", json={
        "username": name, "password": "northbrook-test-pass", "role": role,
        "email": f"{name}@northbrook.example" if email else "", **location,
    })
    assert response.status_code == 201, response.text
    return response.json()


def rule(client, cid, key, audience, target, **location):
    response = client.post(BASE + "/rules", json={
        "type_key": key, "channel_id": cid, "audience": audience, "target": target, **location,
    })
    assert response.status_code == 201, response.text
    return response.json()


def rows(client, **params):
    return client.get(BASE + "/deliveries", params=params).json()["items"]


def test_recipient_scope_permissions_prefs_and_throttle(notices):
    cid = channel(notices)["id"]
    site_a = notices.post("/api/sites", json={"name": "Northbrook Works", "areas": [{"name": "Pump House"}]}).json()
    site_b = notices.post("/api/sites", json={"name": "Northbrook Annex"}).json()
    location = {"site_id": site_a["id"], "area_id": site_a["areas"][0]["id"]}
    allowed = user(notices, "pump-technician", **location)
    outside = user(notices, "annex-technician", site_id=site_b["id"])
    missing = user(notices, "no-email", email=False, **location)
    opted = user(notices, "opted-out", **location)
    denied = user(notices, "read-only", role="viewer", **location)
    rule(notices, cid, "out_of_range", "role", allowed["role_id"])
    rule(notices, cid, "handover.escalated", "dynamic", "escalation_role")
    rule(notices, cid, "handover.escalated", "user", denied["id"])
    with notices.app.state.SessionLocal.begin() as db:
        db.add_all([Preference(user_id=opted["id"], type_key=key, disabled=1)
                    for key in ("out_of_range", "handover.escalated")])
        db.add(Equipment(id="notice-pump", tag="P-101", **location, created_at="2026-01-01", updated_at="2026-01-01"))
        db.flush()
        db.add(Reading(id="notice-reading", entry_id="notice-entry", equipment_id="notice-pump", parameter_key="flow",
                       value=100, ts="2026-01-01", created_at="2026-01-01", remarks="private@northbrook.example"))
        db.flush()
        event = ReadingOutOfRange("notice-reading", "notice-pump", "P-101", "flow", "Flow")
        get_bus().publish(db, event, event, replace(event, quiet=True))
        assert notify(db, "handover.escalated", Draft("Escalated", ("Area: Pump House",), "handover",
                                                     **location, escalation_role="technician")) == 3
    readings = {row["user_id"]: row for row in rows(notices, type_key="out_of_range")}
    assert set(readings) == {allowed["id"], missing["id"]}
    assert readings[allowed["id"]]["suppressed_count"] == 1
    assert readings[missing["id"]]["state"] == "skipped"
    assert "email" in readings[missing["id"]]["error"]
    with notices.app.state.SessionLocal.begin() as db:
        previous = db.get(Delivery, readings[allowed["id"]]["id"])
        previous.created_at = 1767261720  # 2026-01-01 10:02 UTC
        get_bus().publish(db, event)
    with notices.app.state.SessionLocal() as db:
        previous = db.get(Delivery, readings[allowed["id"]]["id"])
        follow_up = db.query(Delivery).filter_by(user_id=allowed["id"], type_key="out_of_range").filter(
            Delivery.id != previous.id).one()
        assert previous.suppressed_count == 1 and "similar since" not in previous.body
        assert "1 similar since 10:02 UTC" in follow_up.body
        assert "1 similar since 10:02 UTC" in follow_up.html
    escalation = {row["user_id"] for row in rows(notices, type_key="handover.escalated")}
    assert opted["id"] in escalation
    assert outside["id"] not in escalation and denied["id"] not in escalation
    assert registry().types["out_of_range"].throttle_seconds == 3600
    with notices.app.state.SessionLocal() as db:
        assert "private@" not in db.get(Delivery, readings[allowed["id"]]["id"]).body
        for definition in registry().types.values():
            sample = render(db, definition.sample())
            assert "@" not in sample.body and "P-101" in sample.body



def test_event_message_uses_only_declared_facts(notices):
    cid = channel(notices)["id"]
    operator = user(notices, "operator")
    rule(notices, cid, "workorder.created", "dynamic", "assignee")
    with notices.app.state.SessionLocal.begin() as db:
        db.add(Setting(key="public_base_url", value="https://plant.northbrook.example", updated_at="2026-01-01"))
        db.add(WorkOrder(id="pump-order", title="Inspect P-101 <seal> at person@northbrook.example +1 555 010 0200",
                         description="Private comments", assignee_id=operator["id"],
                         created_at="2026-01-01", updated_at="2026-01-01"))
        db.flush()
        get_bus().publish(db, WorkOrderCreated("pump-order", "2026-01-01", "manual"))
    result = rows(notices)
    assert len(result) == 1
    with notices.app.state.SessionLocal() as db:
        delivery = db.get(Delivery, result[0]["id"])
        assert "P-101" in delivery.body and "&lt;seal&gt;" in delivery.html
        assert "https://plant.northbrook.example/?view=workorders" in delivery.html
        for private in ("Private comments", "person@", "555", operator["email"]):
            assert private not in delivery.body and private not in delivery.html

def test_manifest_notify_and_failure_are_transactional(settings):
    settings.role = "web"
    settings.modules.enabled = ["seam_notifications"]
    settings.modules.search_paths = [Path(__file__).with_name("modules")]
    with modules.use_modules(settings):
        app = create_app(settings)
        with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
            cid = channel(client, kind="fake", config={})["id"]
            operator = user(client, "operator")
            rule(client, cid, "sample.notice", "user", operator["id"])
            with pytest.raises(TypeError):
                registry().types["new"] = None
            with pytest.raises(RuntimeError, match="registration is closed"):
                get_bus().subscribe(ReadingsRecorded, lambda *_: None, name="extra")
            with app.state.SessionLocal() as db:
                assert notify(db, "sample.notice", Draft("Rollback", ("P-101",), "rollback")) == 1
                db.rollback()
            assert not rows(client)
            with app.state.SessionLocal.begin() as db:
                db.add(Setting(key="caller-write", value="committed", updated_at="2026-01-01"))
                get_bus().publish(db, ReadingsRecorded((), "manual"))
                get_bus().publish(db, ReadingsRecorded(("reading",), "manual"))
                assert notify(db, "sample.notice", Draft("Manual notice", ("P-101",), "manual")) == 1
            with app.state.SessionLocal() as db:
                assert db.get(Setting, "caller-write").value == "committed"
            assert {row["subject"] for row in rows(client)} == {"Northbrook reading", "Manual notice"}


def test_smtp_retry_replay_environment_and_retention(notices, monkeypatch):
    cid = channel(notices)["id"]
    operator = user(notices, "operator")
    rule(notices, cid, "workorder.created", "user", operator["id"])
    calls = []
    errors = [smtplib.SMTPResponseException(451, b"temporary"), smtplib.SMTPResponseException(550, b"private"), None]

    def send(_config, secret, target, message):
        calls.append((secret, target, message))
        error = errors.pop(0) if errors else None
        if error:
            raise error

    monkeypatch.setattr("logentra_server.notifications.EMAIL", replace(registry().channels["email"], send=send))
    # Force the same registry reconstruction used when the configured modules change.
    monkeypatch.setattr("logentra_server.notifications._registry", None)
    monkeypatch.setattr("logentra_server.notifications._manifest_snapshot", None)
    monkeypatch.setenv("LOGBOOK_SMTP_PASSWORD", "fallback-example")
    monkeypatch.setenv("LOGENTRA_SMTP_PASSWORD", "environment-example")
    assert notices.get(f"{BASE}/channels/{cid}").json()["secret_managed"]
    assert notices.patch(f"{BASE}/channels/{cid}", json={"secret": ""}).json()["has_secret"]
    with notices.app.state.SessionLocal.begin() as db:
        assert db.get(Channel, cid).secret == "temporary-example-only"
        assert notify(db, "workorder.created", Draft("Inspection\r\nP-101", ("<Pump>",), "order")) == 1
    factory, settings = notices.app.state.SessionLocal, notices.app.state.settings
    assert dispatch_one(factory, settings)
    row = rows(notices)[0]
    assert row["state"] == "pending" and row["attempts"] == 1
    with factory.begin() as db:
        db.get(Delivery, row["id"]).available_at = time.time() - 1
    assert dispatch_one(factory, settings)
    row = rows(notices)[0]
    assert row["state"] == "dead" and "private" not in row["error"]
    endpoint = f"{BASE}/deliveries/{row['id']}/replay"
    notices.patch(f"{BASE}/channels/{cid}", json={"enabled": False})
    assert notices.post(endpoint, json={"reason": "Relay fixed"}).status_code == 409
    notices.patch(f"{BASE}/channels/{cid}", json={"enabled": True})
    assert notices.post(endpoint, json={"reason": "Relay fixed"}).status_code == 202
    assert notices.post(endpoint, json={"reason": "Relay fixed"}).status_code == 409
    assert notices.post(f"{BASE}/deliveries/missing/replay", json={"reason": "Relay fixed"}).status_code == 404
    assert dispatch_one(factory, settings)
    assert rows(notices, state="delivered")[0]["replays"] == 1
    test_path = f"{BASE}/channels/{cid}/test"
    assert notices.post(test_path, json={"address": "operator@northbrook.example"}).status_code == 200
    assert notices.post(test_path, json={"address": "operator@northbrook.example"}).status_code == 429
    assert all(secret == "environment-example" for secret, _, _ in calls)
    assert calls[0][2].subject == "Inspection P-101" and "&lt;Pump&gt;" in calls[0][2].html
    assert notices.delete(f"{BASE}/channels/{cid}").status_code == 409
    with factory.begin() as db:
        db.get(Delivery, row["id"]).finished_at = time.time() - 31 * 86400
        db.flush()
        purge(db, time.time())
    assert not rows(notices)
    for path in (BASE + "/channels", f"{BASE}/channels/{cid}", "/api/audit"):
        response = notices.get(path)
        assert all(value not in response.text for value in ("environment-example", "temporary-example-only",
                                                             "operator@northbrook.example", "Relay fixed"))


def test_demo_never_queues_or_sends(notices):
    settings = notices.app.state.settings
    cid = channel(notices)["id"]
    operator = user(notices, "operator")
    rule(notices, cid, "workorder.created", "user", operator["id"])
    settings.demo_mode = True
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        assert notify(db, "workorder.created", Draft("Inspection", ("P-101",), "order")) == 0
    assert not rows(notices)
    assert not dispatch_one(factory, settings)
    assert notices.post(f"{BASE}/channels/{cid}/test", json={"address": "operator@northbrook.example"}).status_code == 409


def test_notifications_migration(database_url):
    from alembic import command
    from logentra_server.database import alembic_config, make_engine

    engine = make_engine(database_url)
    try:
        with engine.begin() as connection:
            config = alembic_config(database_url)
            config.attributes["connection"] = connection
            command.upgrade(config, "0014_notifications")
            assert inspect(connection).has_table("notification_deliveries")
            command.downgrade(config, "0013_must_change_password")
            assert not inspect(connection).has_table("notification_channels")
            assert "must_change_password" in {column["name"] for column in inspect(connection).get_columns("users")}
    finally:
        engine.dispose()


def test_notification_rule_prevents_location_deletion_and_validates_digest(notices):
    cid = channel(notices)["id"]
    operator = user(notices, "operator")
    site = notices.post("/api/sites", json={"name": "Northbrook Works", "areas": [{"name": "Pump House"}]}).json()
    area = site["areas"][0]
    site_path = f"/api/sites/{site['id']}"
    area_path = f"{site_path}/areas/{area['id']}"
    assert notices.post(BASE + "/rules", json={
        "channel_id": cid, "type_key": "digest.daily", "audience": "user", "target": operator["id"], "mode": "digest",
    }).status_code == 422
    location_rule = rule(notices, cid, "*", "user", operator["id"], site_id=site["id"], area_id=area["id"])
    for path in (area_path, site_path):
        conflict = notices.delete(path)
        assert conflict.status_code == 409 and "notification rules" in conflict.json()["detail"]
    rule_path = BASE + "/rules/" + location_rule["id"]
    assert notices.patch(rule_path, json={"mode": "digest"}).status_code == 200
    # An area reference blocks its site even if an old rule has no site_id.
    from logentra_server.notifications.models import Rule
    with notices.app.state.SessionLocal.begin() as db:
        db.get(Rule, location_rule["id"]).site_id = None
    conflict = notices.delete(site_path)
    assert conflict.status_code == 409 and "notification rules" in conflict.json()["detail"]
    assert notices.delete(rule_path).status_code == 200
    assert notices.delete(area_path).status_code == 200
    site_rule = rule(notices, cid, "*", "user", operator["id"], site_id=site["id"])
    conflict = notices.delete(site_path)
    assert conflict.status_code == 409 and "notification rules" in conflict.json()["detail"]
    assert notices.delete(BASE + "/rules/" + site_rule["id"]).status_code == 200
    assert notices.delete(site_path).status_code == 200


def test_delivery_target_requires_users_manage(settings):
    settings.auth_mode = "users"
    settings.bootstrap_admin_username = "admin"
    settings.bootstrap_admin_password = "northbrook-admin"
    settings.role = "web"
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        def login(name, password):
            response = client.post("/api/auth/login", json={"username": name, "password": password})
            assert response.status_code == 200, response.text
            return {"Authorization": "Bearer " + response.json()["token"]}

        admin = login("admin", "northbrook-admin")
        client.headers.update(admin)
        supervisor = user(client, "pump-supervisor", role="supervisor")
        cid = channel(client)["id"]
        rule(client, cid, "workorder.created", "user", supervisor["id"])
        with app.state.SessionLocal.begin() as db:
            assert notify(db, "workorder.created", Draft("Inspect P-101", (), "inspection")) == 1
        target = rows(client)[0]
        assert target["target"] == supervisor["email"]
        client.headers.update(login("pump-supervisor", "northbrook-test-pass"))
        masked = rows(client)[0]
        assert "target" not in masked and masked["user_id"] == supervisor["id"]
        users = client.get(BASE + "/rules").json()["users"]
        assert {"id": supervisor["id"], "name": supervisor["username"]} in users


def test_assignment_notices_respect_identity_and_location(notices):
    from logentra_server import workorders
    from logentra_server.models import OutboundWebhook, WebhookDelivery

    site = notices.post("/api/sites", json={"name": "Northbrook Works", "areas": [{"name": "Pump House"}]}).json()
    annex = notices.post("/api/sites", json={"name": "Northbrook Annex"}).json()
    location = {"site_id": site["id"], "area_id": site["areas"][0]["id"]}
    first = user(notices, "first-operator", **location)
    second = user(notices, "second-operator", **location)
    other_site = user(notices, "annex-operator", site_id=annex["id"])
    no_permission = user(notices, "ingest-operator", role="ingest", **location)
    cid = channel(notices)["id"]
    rule(notices, cid, "workorder.assigned", "dynamic", "assignee")
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        db.add(OutboundWebhook(id="assignment-hook", url="https://northbrook.example/hooks",
                               events='["workorder.assigned"]', enabled=1, created_at="2026-01-01"))
        db.add(Equipment(id="assignment-pump", tag="P-101", created_at="2026-01-01",
                         updated_at="2026-01-01", **location))
    created = notices.post("/api/work-orders", json={
        "equipment_id": "assignment-pump", "title": "Inspect P-101 person@northbrook.example",
        "description": "Omit this comment", "priority": "high", "assignee_id": first["id"],
        "due_at": "2026-01-01",
    })
    assert created.status_code == 201, created.text
    wid = created.json()["id"]
    with factory() as db:
        for target, identity in (
            (first, {}),  # Unchanged
            (second, {}),
            (None, {}),
            (first, {"user_id": first["id"]}),  # Self-assignment still publishes a webhook.
            (other_site, {}),
            (no_permission, {}),
            (first, {"actor": "system"}),
            (second, {"fire_webhooks": False}),
        ):
            workorders.update_work_order(db, db.get(WorkOrder, wid), {"assignee_id": target and target["id"]}, **identity)
        workorders.update_work_order(db, db.get(WorkOrder, wid), {"status": "closed", "assignee_id": first["id"]},
                                     force_status=True)
    deliveries = rows(notices, type_key="workorder.assigned")
    assert sorted(row["user_id"] for row in deliveries) == sorted([first["id"], second["id"], first["id"]])
    with factory() as db:
        hooks = db.query(WebhookDelivery).filter_by(event="workorder.assigned").all()
        assert len(hooks) == 6
        body = db.get(Delivery, deliveries[0]["id"]).body
        assert all(fact in body for fact in ("P-101", "Priority: high", "Pump House", "2026-01-01"))
        assert "person@" not in body and "Omit this comment" not in body


def test_inline_inbox_fanout_respects_existing_rules_and_transaction(notices, monkeypatch):
    from logentra_server.notifications.inbox import CHANNEL_ID, InboxItem
    from logentra_server.notifications import outbox

    site = notices.post("/api/sites", json={"name": "Northbrook Works", "areas": [{"name": "Pump House"}]}).json()
    annex = notices.post("/api/sites", json={"name": "Northbrook Annex"}).json()
    location = {"site_id": site["id"], "area_id": site["areas"][0]["id"]}
    operator = user(notices, "pump-tech", email=False, **location)
    user(notices, "annex-tech", site_id=annex["id"])
    denied = user(notices, "ingest-only", role="ingest", **location)
    factory = notices.app.state.SessionLocal
    draft = Draft("Pump reading", ("Equipment: P-101",), "oor:pump:flow", "/?view=logbook",
                  **location, assignee=operator["id"])
    with factory.begin() as db:
        assert notify(db, "out_of_range", draft) == 0
    rule(notices, CHANNEL_ID, "out_of_range", "role", operator["role_id"])
    rule(notices, CHANNEL_ID, "out_of_range", "user", denied["id"])
    rule(notices, CHANNEL_ID, "handover.escalated", "user", operator["id"])
    with factory() as db:
        assert notify(db, "out_of_range", draft) == 1
        item = db.query(InboxItem).one()
        delivery = db.get(Delivery, item.delivery_id)
        assert item.user_id == operator["id"] and item.link_path == "/?view=logbook"
        assert (delivery.state, delivery.available_at, delivery.finished_at) == ("delivered", None, delivery.created_at)
        db.rollback()
    with factory.begin() as db:
        assert db.query(InboxItem).count() == db.query(Delivery).count() == 0
        assert notify(db, "out_of_range", draft) == 1
        assert notify(db, "out_of_range", draft) == 0
        db.add_all([Preference(user_id=operator["id"], type_key=key, disabled=1)
                    for key in ("out_of_range", "handover.escalated")])
    with factory.begin() as db:
        assert notify(db, "out_of_range", replace(draft, dedupe_key="different")) == 0
        assert notify(db, "handover.escalated", draft) == 1
        assert {row.user_id for row in db.query(InboxItem)} == {operator["id"]}
        assert db.query(Delivery).filter_by(type_key="out_of_range").one().suppressed_count == 1

    def failed_inline(db, delivery, user, draft, message):
        original.inline(db, delivery, user, draft, message)
        raise RuntimeError("Inbox insert failed")

    registered = registry()
    original = registered.channels["inbox"]
    broken = replace(original, inline=failed_inline)
    monkeypatch.setattr(outbox, "registry", lambda: replace(registered, channels={**registered.channels, "inbox": broken}))
    with factory.begin() as db:
        db.add(Setting(key="inbox-test-write", value="intact", updated_at="2026-01-01"))
        assert notify(db, "handover.escalated", draft) == 0
    with factory() as db:
        assert db.get(Setting, "inbox-test-write").value == "intact"
        assert db.query(InboxItem).count() == db.query(Delivery).count() == 2

    notices.app.state.settings.demo_mode = True
    with factory.begin() as db:
        assert notify(db, "handover.escalated", draft) == 0


def test_inbox_quiet_event_and_example_content(notices):
    from logentra_server.notifications.inbox import CHANNEL_ID, InboxItem
    from logentra_server.models import User

    operator = user(notices, "pump-tech", email=False)
    rule(notices, CHANNEL_ID, "out_of_range", "user", operator["id"])
    with notices.app.state.SessionLocal.begin() as db:
        db.add(Equipment(id="quiet-pump", tag="P-101", created_at="2026-01-01", updated_at="2026-01-01"))
        db.flush()
        db.add(Reading(id="quiet-reading", entry_id="quiet-entry", equipment_id="quiet-pump", parameter_key="flow",
                       value=100, ts="2026-01-01", created_at="2026-01-01"))
        db.flush()
        get_bus().publish(db, ReadingOutOfRange("quiet-reading", "quiet-pump", "P-101", "flow", "Flow", quiet=True))
        assert db.query(InboxItem).count() == 0
        for definition in registry().types.values():
            example = definition.sample()
            transport = registry().channels["inbox"]
            delivery = Delivery(id=f"sample:{definition.key}", user_id=operator["id"], type_key=definition.key, created_at=0)
            transport.inline(db, delivery, db.get(User, operator["id"]), example, render(db, example))
            item = next(row for row in db.new if isinstance(row, InboxItem) and row.id == delivery.id)
            assert "P-101" in item.body and "@" not in item.body
            assert not any(sum(ch.isdigit() for ch in word) >= 10 for word in item.body.split())
            db.expunge(item)
            db.expunge(delivery)


def test_builtin_inbox_channel_guards(notices):
    path = BASE + "/channels/nch_inbox"
    assert notices.get(path).json()["name"] == "In-app inbox"
    assert notices.delete(path).status_code == 409
    for body in ({"enabled": False}, {"kind": "email"}):
        assert notices.patch(path, json=body).status_code == 409
    assert notices.post(BASE + "/channels", json={"kind": "inbox", "name": "Duplicate", "config": {}}).status_code == 409
    assert notices.get(BASE + "/inbox").status_code == 403


def test_inbox_api_rechecks_ownership_permissions_and_scope(settings):
    from logentra_server.notifications.inbox import CHANNEL_ID, InboxItem

    settings.auth_mode = "users"
    settings.bootstrap_admin_username = "admin"
    settings.bootstrap_admin_password = "northbrook-admin"
    settings.role = "web"
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        def headers(name, password):
            response = client.post("/api/auth/login", json={"username": name, "password": password})
            return {"Authorization": "Bearer " + response.json()["token"]}

        admin = headers("admin", "northbrook-admin")
        client.headers.update(admin)
        site = client.post("/api/sites", json={"name": "Northbrook Works", "areas": [{"name": "Pump House"}]}).json()
        annex = client.post("/api/sites", json={"name": "Northbrook Annex"}).json()
        location = {"site_id": site["id"], "area_id": site["areas"][0]["id"]}
        operator = user(client, "pump-tech")
        other = user(client, "other-tech", **location)
        for account in (operator, other):
            rule(client, CHANNEL_ID, "*", "user", account["id"])
        token = headers("pump-tech", "northbrook-test-pass")
        key = client.post(f"/api/users/{operator['id']}/api-keys", json={}, headers=admin)
        with app.state.SessionLocal.begin() as db:
            notify(db, "workorder.created", Draft("Inspect P-101", (), "order", **location))
            notify(db, "out_of_range", Draft("Pump reading", (), "reading", **location))
            db.add(InboxItem(id="unknown-item", user_id=operator["id"], type_key="removed.type", title="Hidden",
                             body="", link_path="", dedupe_key="", created_at=0))
        path = BASE + "/inbox"
        if key.status_code >= 300:
            pytest.fail(key.text)
        client.headers.clear()
        assert client.get(path, headers={"X-API-Key": key.json()["key"]}).status_code == 403
        client.headers.update(token)
        first = client.get(path, params={"page_size": 1}).json()
        second = client.get(path, params={"page_size": 1, "page": 2}).json()
        assert first["total"] == first["unread_count"] == 2
        assert first["items"][0]["id"] != second["items"][0]["id"]
        assert client.get(path, params={"state": "unknown"}).status_code == 422
        assert client.get(path, params={"type_key": "out_of_range"}).json()["total"] == 1
        iid = first["items"][0]["id"]
        assert client.post(f"{path}/{iid}/read").status_code == 200
        old = client.get(path).json()["items"][0]["read_at"]
        assert client.post(f"{path}/{iid}/read").status_code == 200
        assert client.get(path).json()["items"][0]["read_at"] == old
        assert client.get(path + "/unread-count").json() == {"unread_count": 1}
        assert client.post(f"{path}/{iid}/unread").status_code == 200
        other_id = client.get(path, headers=headers("other-tech", "northbrook-test-pass")).json()["items"][0]["id"]
        assert client.post(f"{path}/{other_id}/read").status_code == 404
        assert client.post(path + "/read", json={"ids": [iid, other_id]}).json() == {"updated": 1}
        assert client.post(path + "/read", json={"all": True}).json() == {"updated": 1}
        assert client.get(path, params={"state": "unread"}).json()["total"] == 0

        assert client.patch(f"/api/users/{operator['id']}", json={"site_id": annex["id"]}, headers=admin).status_code == 200
        assert client.get(path).json()["total"] == 0
        assert client.delete(f"{path}/{iid}").status_code == 404
        assert client.patch(f"/api/users/{operator['id']}", json={"site_id": None, "role": "ingest"}, headers=admin).status_code == 200
        assert client.get(path).json()["total"] == 0
        assert client.post(f"{path}/{iid}/unread").status_code == 404
        assert client.patch(f"/api/users/{operator['id']}", json={"role": "technician"}, headers=admin).status_code == 200
        assert client.delete(f"{path}/{iid}").status_code == 200
        assert client.get(path).json()["total"] == 1


def test_inbox_retention(notices):
    from logentra_server.notifications.inbox import InboxItem

    one = user(notices, "pump-tech")
    two = user(notices, "spare-tech")
    now = time.time()
    day = 86400

    def item(identifier, user_id, created_at, **states):
        return InboxItem(id=identifier, user_id=user_id, created_at=created_at, type_key="out_of_range",
                         title="P-101", body="", link_path="", dedupe_key="", **states)

    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        db.add_all(item(f"inbox-{i}", one["id"], now - i) for i in range(502))
        db.add_all([
            item("old-read", two["id"], now - 31 * day, read_at=now),
            item("old-unread", two["id"], now - 91 * day),
            item("unread-keep", two["id"], now - 31 * day),
            item("archived", two["id"], now, archived_at=now),
        ])
    with factory.begin() as db:
        purge(db, now)
        assert db.query(InboxItem).filter_by(user_id=one["id"]).count() == 500
        assert db.get(InboxItem, "inbox-499") is not None
        assert db.get(InboxItem, "inbox-500") is None
        assert db.query(InboxItem.id).filter_by(user_id=two["id"]).all() == [("unread-keep",)]


def test_inbox_migration_preserves_referencing_rules(database_url, settings):
    from alembic import command
    from logentra_server.database import alembic_config
    from logentra_server.notifications.inbox import CHANNEL_ID

    settings.database_url = database_url
    settings.role = "web"
    with modules.use_modules(settings):
        app = create_app(settings)
        factory = app.state.SessionLocal
        config = alembic_config(database_url, settings=settings)
        with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
            operator = user(client, "pump-tech")
            created = rule(client, CHANNEL_ID, "*", "user", operator["id"])
            try:
                command.downgrade(config, "0014_notifications")
                with factory() as db:
                    assert db.get(Channel, CHANNEL_ID) is not None
                assert not inspect(app.state.engine).has_table("notification_inbox")
                command.upgrade(config, "0015_notification_inbox")
                command.upgrade(config, "0015_notification_inbox")
                with factory() as db:
                    assert db.query(Channel).filter_by(kind="inbox").count() == 1
                command.upgrade(config, "0018_notification_presets")
                assert client.delete(BASE + "/rules/" + created["id"]).status_code == 200
                command.downgrade(config, "0014_notifications")
                with factory() as db:
                    assert db.get(Channel, CHANNEL_ID) is None
            finally:
                command.upgrade(config, "0018_notification_presets")
