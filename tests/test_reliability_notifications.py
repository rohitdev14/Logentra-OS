from datetime import date, timedelta

from logentra_server import modules
from logentra_server.bus import get_bus
from logentra_server.models import AuditLog, Equipment, User, WorkOrder
from logentra_server.modules.reliability import failures
from logentra_server.modules.reliability.events import FailureRecorded
from logentra_server.modules.reliability.models import Failure, Setting
from logentra_server.modules.reliability.notifications import TYPE, repeat_failure, week
from logentra_server.notifications import digest
from logentra_server.notifications.inbox import CHANNEL_ID, InboxItem
from logentra_server.notifications.models import Channel, Delivery, Preference, Rule
from logentra_server.utils import loads

from test_notification_chat import room_channel
from test_notification_digest import epoch
from test_notification_presets import PRESETS, apply
from test_notifications import notices as notices, rule, user
from test_reliability_codes import BASE as REL
from test_reliability_failures import order, paths

SETTINGS = REL + "/settings"
PRESET = "reliability_repeat_failures"


def site(client, name="Northbrook Works", zone="America/New_York"):
    response = client.post("/api/sites", json={"name": name, "timezone": zone, "areas": [{"name": "Pump House"}]})
    assert response.status_code == 201, response.text
    data = response.json()
    return {"site_id": data["id"], "area_id": data["areas"][0]["id"]}


def asset(client, tag="P-101", **location):
    response = client.post("/api/equipment", json={"values": {"fld_tag": tag}, **location})
    assert response.status_code == 201, response.text
    identifier = response.json()["id"]
    with client.app.state.SessionLocal.begin() as db:
        db.get(Equipment, identifier).created_at = "2025-01-01"
    return identifier


def save(client, machine, failed, *, restored=None, wid=None, answer=True):
    row = {"id": wid} if wid else order(client, equipment=machine)
    response = client.put(paths(row)[1], json={"is_failure": answer, "failed_at": failed, "restored_at": restored})
    assert response.status_code == 200, response.text
    return row["id"]


def deliveries(db):
    return db.query(Delivery).filter_by(type_key=TYPE)


def test_crossing_counts_saved_records_and_dedupes_flips(notices, monkeypatch):
    location = site(notices)
    machine = asset(notices, **location)
    factory = notices.app.state.SessionLocal
    lead = user(notices, "pump-lead", role="supervisor", **location)
    save(notices, machine, "2026-01-01T10:00:00Z")
    save(notices, machine, "2026-01-02T10:00:00Z")
    first_crossing = save(notices, machine, "2026-01-03T10:00:00Z")
    with factory() as db:
        assert deliveries(db).count() == 0
    apply(notices, PRESET)

    original_bus = failures.get_bus

    class SilentBus:
        def publish(self, *args):
            pass

    monkeypatch.setattr(failures, "get_bus", SilentBus)
    for day in (1, 2):
        save(notices, machine, f"2026-03-0{day}T03:00:00Z")
        with factory() as db:
            assert deliveries(db).count() == 0
    monkeypatch.setattr(failures, "get_bus", original_bus)
    crossing_time = "2026-03-03T03:00:00Z"
    crossing = save(notices, machine, crossing_time)
    save(notices, machine, "2026-03-04T03:00:00Z")
    save(notices, machine, crossing_time, wid=crossing)
    save(notices, machine, crossing_time, wid=crossing, answer=False)
    save(notices, machine, crossing_time, wid=crossing)
    with factory.begin() as db:
        notice = deliveries(db).one()
        assert notice.user_id == lead["id"] and notice.state == "delivered"
        assert notice.dedupe_key == f"{TYPE}:{machine}:{crossing}"
        assert notice.suppressed_count == 1
        assert notice.body.splitlines() == ["Equipment: P-101", "Failures: 3 in 30 days", "Latest failure: 2026-03-02"]
        item = db.query(InboxItem).filter_by(type_key=TYPE).one()
        assert item.link_path == "/?view=reliability.summary" and item.severity == "warning"
        assert repeat_failure(db, FailureRecorded(crossing, machine, crossing_time)) is not None
        get_bus().publish(db, FailureRecorded(crossing, machine, crossing_time))
    save(notices, machine, "2026-01-03T11:00:00Z", wid=first_crossing)
    for day in (1, 2, 3):
        new_crossing = save(notices, machine, f"2026-05-0{day}T03:00:00Z")
    with factory() as db:
        assert {row.dedupe_key for row in deliveries(db)} == {f"{TYPE}:{machine}:{wid}" for wid in (crossing, new_crossing)}


def test_custom_window_ignores_invalid_unanswered_and_preventive(notices):
    assert notices.patch(SETTINGS, json={"repeat_failure_count": 2, "repeat_failure_days": 2}).status_code == 200
    machine = asset(notices)
    factory = notices.app.state.SessionLocal
    allowed = user(notices, "pump-tech")
    rule(notices, CHANNEL_ID, TYPE, "user", allowed["id"], mode="digest")
    save(notices, machine, "2026-04-01T10:00:00Z")
    save(notices, machine, "2026-04-02T10:00:00Z", answer=None)
    invalid = order(notices, equipment=machine)
    planned = order(notices, equipment=machine, work_type="preventive")
    with factory.begin() as db:
        for row, restored in ((invalid, "2026-04-01T10:00:00Z"), (planned, None)):
            stamp = "2026-04-02T10:00:00Z"
            db.add(Failure(work_order_id=row["id"], is_failure=1, kind="failure", failed_at=stamp,
                           restored_at=restored, created_at=stamp, updated_at=stamp))
    save(notices, machine, "2026-04-03T10:00:00Z")  # Exactly two days after the first.
    with factory() as db:
        assert deliveries(db).count() == 0
    save(notices, machine, "2026-04-04T10:00:00Z")
    with factory() as db:
        delivery = deliveries(db).one()
        assert delivery.state == "held" and "Failures: 2 in 2 days" in delivery.body


def test_scope_optout_rooms_and_demo_suppression(notices):
    local = site(notices)
    remote = site(notices, "Northbrook Annex")
    machine = asset(notices, **local)
    remote_asset = asset(notices, "P-102", **remote)
    local_user = user(notices, "pump-tech", **local)
    remote_user = user(notices, "annex-tech", **remote)
    opted = user(notices, "opted-out", **local)
    viewer = user(notices, "viewer", role="viewer", **local)
    rule(notices, CHANNEL_ID, TYPE, "role", local_user["role_id"])
    rule(notices, CHANNEL_ID, TYPE, "user", viewer["id"])
    room = room_channel(notices)["id"]
    local_rule = rule(notices, room, TYPE, "room", "-", **local)
    remote_rule = rule(notices, room, TYPE, "room", "-", **remote)
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        db.add(Preference(user_id=opted["id"], type_key=TYPE, disabled=1))
    for day in (1, 2, 3):
        save(notices, machine, f"2026-04-0{day}T10:00:00Z")
    with factory() as db:
        assert {(row.user_id, row.rule_id) for row in deliveries(db) if row.user_id is None} == {(None, local_rule["id"])}
        assert {row.user_id for row in deliveries(db) if row.user_id} == {local_user["id"]}
    for day in (1, 2, 3):
        stamp = f"2026-04-0{day}T10:00:00Z"
        wid = order(notices, equipment=remote_asset)["id"]
        with factory.begin() as db:
            config = db.info["notification_settings"]
            config.demo_mode = True
            try:
                failures.save(db, db.get(WorkOrder, wid), {"is_failure": True, "failed_at": stamp,
                              "restored_at": None, "codes": {}, "note": None}, "demo", None)
            finally:
                config.demo_mode = False
    with factory() as db:
        assert deliveries(db).count() == 2
        assert deliveries(db).filter_by(rule_id=remote_rule["id"]).count() == 0
        assert deliveries(db).filter_by(user_id=remote_user["id"]).count() == 0


def test_week_uses_recipient_monday_permissions_and_scope(notices):
    local = site(notices)
    remote = site(notices, "Northbrook Annex", "Asia/Singapore")
    pump = asset(notices, **local)
    annex_pump = asset(notices, "P-102", **remote)
    technician = user(notices, "pump-tech", **local)
    outsider = user(notices, "read-only", role="viewer", **local)
    assert notices.patch(SETTINGS, json={"tracking_start": "2026-01-01T00:00:00Z"}).status_code == 200
    factory = notices.app.state.SessionLocal
    for machine, start, stop in (
        (pump, "08T23:59:00", "09T04:30:00"),
        (pump, "09T04:00:00", "09T06:00:00"),
        (pump, "09T05:00:00", "09T07:00:00"),
        (annex_pump, "09T04:30:00", "09T06:00:00"),
    ):
        save(notices, machine, f"2026-03-{start}Z", restored=f"2026-03-{stop}Z")
    now = epoch("2026-03-09T12:00:00Z")
    with factory() as db:
        assert week(db, digest.Recipient(None, **local), now) == ["Failures this week: 2, downtime 3 h"]
        assert week(db, digest.Recipient(None, **remote), now) == ["Failures this week: 1, downtime 1.5 h"]
        assert week(db, digest.Recipient(db.get(User, outsider["id"]), **local), now) == []
        monday = epoch("2026-03-09T04:00:00Z")
        assert week(db, digest.Recipient(None, **local), monday) == []
    assert digest.tick(factory, now) == 0
    rule(notices, CHANNEL_ID, "digest.daily", "user", technician["id"])
    rule(notices, CHANNEL_ID, "digest.daily", "user", outsider["id"])
    room = room_channel(notices)["id"]
    rule(notices, room, "digest.daily", "room", "-", **remote)
    assert digest.tick(factory, now) == 2
    with factory() as db:
        assert "Reliability this week\nFailures this week: 2, downtime 3 h" in db.query(InboxItem).one().body
        assert "Failures this week: 1, downtime 1.5 h" in db.query(Delivery).filter_by(channel_id=room).one().body


def test_settings_defaults_insert_bounds_audit_and_permissions(notices):
    factory = notices.app.state.SessionLocal
    defaults = notices.get(SETTINGS).json()
    assert (defaults["repeat_failure_count"], defaults["repeat_failure_days"]) == (3, 30)
    with factory() as db:
        assert db.get(Setting, "repeat_failure_days") is None
    for field, value in (("count", 1), ("count", 51), ("days", 0), ("days", 366), ("days", True),
                         ("days", "30"), ("days", 3.5), ("count", None)):
        assert notices.patch(SETTINGS, json={f"repeat_failure_{field}": value}).status_code == 400
    response = notices.patch(SETTINGS, json={"repeat_failure_count": 50, "repeat_failure_days": 1})
    assert response.status_code == 200, response.text
    assert response.json()["repeat_failure_count"] == 50 and response.json()["repeat_failure_days"] == 1
    with factory() as db:
        assert db.get(Setting, "repeat_failure_days").value == "1"
        changes = loads(db.query(AuditLog).filter_by(action="reliability_settings_updated").one().detail)
        assert changes["repeat_failure_count"] == {"from": 3, "to": 50}
        assert changes["repeat_failure_days"] == {"from": 30, "to": 1}


def test_preset_preview_apply_and_removal_with_module_disabled(notices, monkeypatch):
    catalog = {row["key"]: row for row in notices.get(PRESETS).json()}
    assert catalog[PRESET]["title"] == "Repeat failures to supervisors" and catalog[PRESET]["slots"] == []
    preview = apply(notices, PRESET, dry_run=True)
    assert apply(notices, PRESET) == preview
    created, = preview["created"]
    assert (created["type_key"], created["channel_id"], created["audience"], created["mode"]) == (
        TYPE, CHANNEL_ID, "role", "immediate",
    )
    assert apply(notices, PRESET)["skipped"][0]["reason"] == "Already exists"
    with notices.app.state.SessionLocal.begin() as db:
        assert db.query(Channel).count() == 1
        db.query(Rule).filter_by(preset_key=PRESET).one().mode = "digest"
    assert apply(notices, PRESET, dry_run=True)["skipped"][0]["reason"] == "Already exists with a different delivery mode"
    enabled = tuple(manifest for manifest in modules.current() if manifest.name != "reliability")
    monkeypatch.setattr(modules, "current", lambda: enabled)
    assert notices.delete(f"{PRESETS}/{PRESET}/rules").json() == {"removed": 1}
    assert notices.delete(f"{PRESETS}/{PRESET}/rules").status_code == 404


def test_normal_demo_load_does_not_backdate_history(notices):
    tracking = notices.get(SETTINGS).json()["tracking_start"]
    assert notices.post("/api/demo").status_code == 200
    assert notices.get(SETTINGS).json()["tracking_start"] == tracking
    with notices.app.state.SessionLocal() as db:
        created = date.fromisoformat(db.get(Equipment, "eq_p101").created_at[:10])
        assert created >= date.today() - timedelta(days=22)


def test_crossing_breaks_equal_failure_times_by_order_id(notices):
    machine = asset(notices)
    factory = notices.app.state.SessionLocal
    stamp = "2026-04-09T12:00:00Z"
    with factory.begin() as db:
        for work_id in ("wo_c", "wo_a", "wo_d", "wo_b"):
            db.add(WorkOrder(id=work_id, title="Inspect P-101", equipment_id=machine,
                             created_at=stamp, updated_at=stamp, work_type="corrective"))
            db.flush()
            db.add(Failure(work_order_id=work_id, is_failure=1, kind="failure",
                           failed_at=stamp, created_at=stamp, updated_at=stamp))
        db.flush()
        assert repeat_failure(db, FailureRecorded("wo_b", machine, stamp)) is None
        assert repeat_failure(db, FailureRecorded("wo_d", machine, stamp)) is None
        draft = repeat_failure(db, FailureRecorded("wo_c", machine, stamp))
        assert draft.dedupe_key == f"{TYPE}:{machine}:wo_c"
        assert "Failures: 4 in 30 days" in draft.facts
