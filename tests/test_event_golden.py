"""Characterize the delivery rows and audit trail at the real write boundaries."""

import json
import re
from datetime import datetime, timedelta, timezone

import pytest

import test_shiftlog
from logentra_server import events, handovers, service
from logentra_server.models import AuditLog, OutboundWebhook, WebhookDelivery, WorkOrder
from logentra_server.routers import handovers as handover_routes, shifts as shift_routes
from logentra_server.utils import utcnow_iso
from test_documents import _upload
from test_record_approval import PUNCH, action, create_record, snapshot, sync_record
from test_shiftlog import post, rostered_shift


FIXED_NOW = datetime(2026, 11, 22, 8, tzinfo=timezone.utc)
READING_TS = "2026-11-22T07:00:00Z"


class FixedClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return FIXED_NOW.astimezone(tz) if tz else FIXED_NOW.replace(tzinfo=None)


@pytest.fixture
def settings(settings):
    # Pin the pre-extension contract. Module webhook payloads have their own tests.
    settings.modules.enabled = ["pm_schedules"]
    return settings


@pytest.fixture
def fixed_workers(monkeypatch):
    monkeypatch.setattr(events.DeliveryWorker, "start", lambda self: None)
    monkeypatch.setattr(handovers.EscalationWorker, "start", lambda self: None)
    monkeypatch.setattr(events.DeliveryWorker, "stop", lambda self: None)
    monkeypatch.setattr(handovers.EscalationWorker, "stop", lambda self: None)
    for module in (test_shiftlog, handover_routes, shift_routes):
        monkeypatch.setattr(module, "datetime", FixedClock)


def add_webhook(client, identifier, subscription):
    with client.app.state.SessionLocal.begin() as db:
        db.add(OutboundWebhook(id=identifier, url="https://example.invalid/hook",
                               events=json.dumps(subscription), enabled=1, created_at=utcnow_iso()))


@pytest.fixture
def golden(fixed_workers, client, monkeypatch):
    add_webhook(client, "all", ["*"])
    deliveries, audits = [], []
    enqueue, audit = events.enqueue, service.audit

    def track_enqueue(db, event, payload):
        result = enqueue(db, event, payload)
        deliveries.extend(row["id"] for row in result if row["webhook_id"] == "all")
        return result

    def track_audit(db, *args, **kwargs):
        pending = set(db.new)
        result = audit(db, *args, **kwargs)
        audits.extend(row.id for row in db.new if row not in pending and isinstance(row, AuditLog))
        return result

    monkeypatch.setattr(events, "enqueue", track_enqueue)
    monkeypatch.setattr(service, "audit", track_audit)
    return client, deliveries, audits


def assert_golden(golden, after, expected):
    client, deliveries, audits = golden
    # Keep repeated IDs distinguishable and preserve the JSON key order.
    ids = {}

    def normalize(value, key=None):
        if isinstance(value, dict):
            return {k: normalize(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [normalize(item) for item in value]
        if isinstance(value, str):
            if match := re.fullmatch(r"([a-z_]+)_[0-9a-f]{14}", value):
                return ids.setdefault(value, f"<{match[1]}:{len(ids) + 1}>")
            if key == "snapshot_sha256":
                assert re.fullmatch(r"[0-9a-f]{64}", value)
                return "<hash>"
            if key in {"at", "created_at", "updated_at", "closed_at", "completed_at", "acted_at", "started_at"}:
                datetime.fromisoformat(value)
                return "<time>"
        return value

    with client.app.state.SessionLocal() as db:
        actual = []
        for identifier in deliveries:
            row = db.get(WebhookDelivery, identifier)
            assert row.webhook_id == "all"
            payload = json.loads(row.payload)
            assert row.payload == json.dumps(payload, ensure_ascii=False)
            actual.append([row.event, normalize(payload)])
        for identifier in audits[after:]:
            row = db.get(AuditLog, identifier)
            actual.append([row.action, row.entity_type, normalize(row.entity_id), normalize(json.loads(row.detail) if row.detail is not None else None)])
    assert "\n".join(json.dumps(row, ensure_ascii=False) for row in actual) == expected.strip()


def test_ingest_and_work_order_golden(golden):
    client, deliveries, audits = golden
    post(client, "/equipment", {
        "id": "eq_pump", "values": {"fld_tag": "P-101"},
        "params": [{"key": "vibration", "label": "Vibration", "max": 5}],
    })
    post(client, "/work-order-rules", {"equipment_id": "eq_pump", "enabled": True})
    add_webhook(client, "closed_only", ["workorder.closed"])
    after = len(audits)
    readings = [
        {"equipment_id": "eq_pump", "parameter": "vibration", "value": value, "ts": READING_TS}
        for value in (8, 9)
    ]
    result = post(client, "/readings/bulk", {"readings": readings}, 200)
    with client.app.state.SessionLocal() as db:
        order_id, = result["work_orders"]
        order = db.get(WorkOrder, order_id)
        assert order.linked_reading_id == result["ids"][0]
        rows = [db.get(WebhookDelivery, item["id"]) for item in result["webhooks"]]
        assert [row.event for row in rows] == ["out_of_range", "out_of_range"]
        assert [row.id for row in rows] == deliveries[:2]
        assert result["webhooks"] == [{"id": row.id, "webhook_id": row.webhook_id, "state": row.state} for row in rows]
    for status in ("in_progress", "done", "closed"):
        post(client, f"/work-orders/{order_id}/transition", {"status": status}, 200)
    with client.app.state.SessionLocal() as db:
        quiet = service.ingest_readings(db, readings[:1], source="demo", fire_webhooks=False, commit=False)
        assert quiet["webhooks"] == []
        new_id, = quiet["work_orders"]
        with client.app.state.SessionLocal() as observer:
            assert observer.get(WorkOrder, new_id) is None
        db.commit()
        restricted, = db.query(WebhookDelivery).filter_by(webhook_id="closed_only").all()
        assert restricted.event == "workorder.closed"
        assert restricted.payload == db.query(WebhookDelivery).filter_by(
            webhook_id="all", event="workorder.closed").one().payload
    assert_golden(golden, after, INGEST_GOLDEN)


def test_record_golden(golden):
    client, _, audits = golden
    draft = create_record(client, ready=True)
    sync_record(client, {**draft, "punches": [PUNCH]})
    after = len(audits)
    submitted = action(client, "submit", snapshot(client))
    returned = action(client, "return", submitted, comment="Recheck the guard")
    submitted = action(client, "submit", returned)
    approved = action(client, "approve", submitted, comment="Verified on rounds")
    closed = {**approved["punches"][0], "status": "Closed", "closed": "2026-11-27"}
    sync_record(client, {**approved, "punches": [closed]})
    assert_golden(golden, after, RECORD_GOLDEN)


def test_document_golden(golden):
    client, _, audits = golden
    route_id = client.get("/api/approval-routes").json()[0]["id"]
    after = len(audits)
    for title, review in (
        ("Valve checklist", [("approve", {}), ("approve", {})]),
        ("Pump checklist", [("return", {"comment": "Revise section 2"})]),
        ("Guard checklist", [("reject", {"comment": "Wrong asset"})]),
    ):
        response = _upload(client, title=title)
        assert response.status_code == 201, response.text
        path = f"/documents/{response.json()['id']}"
        post(client, path + "/submit", {"route_id": route_id}, 200)
        for step, data in review:
            post(client, path + "/" + step, data, 200)
    assert_golden(golden, after, DOCUMENT_GOLDEN)


def test_handover_golden(golden):
    client, _, audits = golden
    shift = rostered_shift(client)
    after = len(audits)
    end = datetime.fromisoformat(shift["ends_at"])
    with client.app.state.SessionLocal() as db:
        assert handovers.process_notifications(db, end - timedelta(minutes=5)) == {"reminded": 1, "escalated": 0}
    draft = client.get(f"/api/shifts/{shift['id']}/handover").json()
    path = f"/handovers/{draft['id']}"
    signed = post(client, path + "/sign-off", {"summary": "Monitor pump P-101"}, 200)
    due = datetime.fromisoformat(signed["ack_due_at"])
    with client.app.state.SessionLocal() as db:
        assert handovers.process_notifications(db, due + timedelta(seconds=1)) == {"reminded": 0, "escalated": 1}
    replacement = post(client, path + "/return", {"reason": "Clarify set point"}, 200)
    path = f"/handovers/{replacement['id']}"
    post(client, path + "/sign-off", {"summary": "Recheck the pump set point"}, 200)
    post(client, path + "/acknowledge", {"comment": "Rounds underway"}, 200)
    assert_golden(golden, after, HANDOVER_GOLDEN)


def test_assignment_golden(golden):
    client, deliveries, audits = golden
    post(client, "/users", {"id": "pump-tech", "username": "operator", "password": "northbrook-example",
                           "role": "technician"})
    after = len(audits)
    post(client, "/work-orders", {"id": "pump-order", "title": "Inspect P-101", "assignee_id": "pump-tech"})
    assert_golden(golden, after, ASSIGNMENT_GOLDEN)


ASSIGNMENT_GOLDEN = """
["workorder.created", {"event": "workorder.created", "at": "<time>", "work_order": {"id": "pump-order", "title": "Inspect P-101", "description": "", "status": "open", "priority": "medium", "work_type": "corrective", "equipment_id": null, "tag": null, "site_id": null, "area_id": null, "assignee_id": "pump-tech", "assignee": "operator", "created_by_id": null, "created_by": null, "due_at": null, "started_at": null, "completed_at": null, "closed_at": null, "linked_reading_id": null, "linked_annotation_id": null, "linked_punch_id": null, "linked_record_id": null, "parameter_key": null, "labour_minutes": 0, "labour_notes": "", "source": "manual", "created_at": "<time>", "updated_at": "<time>", "comments": [], "attachments": [], "labour": []}}]
["workorder.assigned", {"event": "workorder.assigned", "at": "<time>", "work_order": {"id": "pump-order", "title": "Inspect P-101", "description": "", "status": "open", "priority": "medium", "work_type": "corrective", "equipment_id": null, "tag": null, "site_id": null, "area_id": null, "assignee_id": "pump-tech", "assignee": "operator", "created_by_id": null, "created_by": null, "due_at": null, "started_at": null, "completed_at": null, "closed_at": null, "linked_reading_id": null, "linked_annotation_id": null, "linked_punch_id": null, "linked_record_id": null, "parameter_key": null, "labour_minutes": 0, "labour_notes": "", "source": "manual", "created_at": "<time>", "updated_at": "<time>", "comments": [], "attachments": [], "labour": []}}]
["create", "work_order", "pump-order", {"title": "Inspect P-101"}]
"""

INGEST_GOLDEN = """
["out_of_range", {"event": "out_of_range", "at": "<time>", "reading_id": "<rd:1>", "entry_id": "<log:2>", "equipment_id": "eq_pump", "tag": "P-101", "parameter": "vibration", "parameter_label": "Vibration", "value": 8.0, "min": null, "max": 5.0, "ts": "2026-11-22T07:00:00Z", "source": "api", "acknowledged": false}]
["out_of_range", {"event": "out_of_range", "at": "<time>", "reading_id": "<rd:3>", "entry_id": "<log:4>", "equipment_id": "eq_pump", "tag": "P-101", "parameter": "vibration", "parameter_label": "Vibration", "value": 9.0, "min": null, "max": 5.0, "ts": "2026-11-22T07:00:00Z", "source": "api", "acknowledged": false}]
["workorder.created", {"event": "workorder.created", "at": "<time>", "work_order": {"id": "<wo:5>", "title": "Out of range: P-101 vibration = 8.0", "description": "Auto-created from an out-of-range reading at 2026-11-22 07:00 (UTC).", "status": "open", "priority": "medium", "work_type": "corrective", "equipment_id": "eq_pump", "tag": "P-101", "site_id": null, "area_id": null, "assignee_id": null, "assignee": null, "created_by_id": null, "created_by": null, "due_at": null, "started_at": null, "completed_at": null, "closed_at": null, "linked_reading_id": "<rd:1>", "linked_annotation_id": null, "linked_punch_id": null, "linked_record_id": null, "parameter_key": "vibration", "labour_minutes": 0, "labour_notes": "", "source": "auto_oor", "created_at": "<time>", "updated_at": "<time>", "comments": [], "attachments": [], "labour": []}, "ts": "2026-11-22T07:00:00Z"}]
["workorder.updated", {"event": "workorder.updated", "at": "<time>", "work_order": {"id": "<wo:5>", "title": "Out of range: P-101 vibration = 8.0", "description": "Auto-created from an out-of-range reading at 2026-11-22 07:00 (UTC).", "status": "in_progress", "priority": "medium", "work_type": "corrective", "equipment_id": "eq_pump", "tag": "P-101", "site_id": null, "area_id": null, "assignee_id": null, "assignee": null, "created_by_id": null, "created_by": null, "due_at": null, "started_at": "<time>", "completed_at": null, "closed_at": null, "linked_reading_id": "<rd:1>", "linked_annotation_id": null, "linked_punch_id": null, "linked_record_id": null, "parameter_key": "vibration", "labour_minutes": 0, "labour_notes": "", "source": "auto_oor", "created_at": "<time>", "updated_at": "<time>", "comments": [], "attachments": [], "labour": []}}]
["workorder.updated", {"event": "workorder.updated", "at": "<time>", "work_order": {"id": "<wo:5>", "title": "Out of range: P-101 vibration = 8.0", "description": "Auto-created from an out-of-range reading at 2026-11-22 07:00 (UTC).", "status": "done", "priority": "medium", "work_type": "corrective", "equipment_id": "eq_pump", "tag": "P-101", "site_id": null, "area_id": null, "assignee_id": null, "assignee": null, "created_by_id": null, "created_by": null, "due_at": null, "started_at": "<time>", "completed_at": "<time>", "closed_at": null, "linked_reading_id": "<rd:1>", "linked_annotation_id": null, "linked_punch_id": null, "linked_record_id": null, "parameter_key": "vibration", "labour_minutes": 0, "labour_notes": "", "source": "auto_oor", "created_at": "<time>", "updated_at": "<time>", "comments": [], "attachments": [], "labour": []}}]
["workorder.closed", {"event": "workorder.closed", "at": "<time>", "work_order": {"id": "<wo:5>", "title": "Out of range: P-101 vibration = 8.0", "description": "Auto-created from an out-of-range reading at 2026-11-22 07:00 (UTC).", "status": "closed", "priority": "medium", "work_type": "corrective", "equipment_id": "eq_pump", "tag": "P-101", "site_id": null, "area_id": null, "assignee_id": null, "assignee": null, "created_by_id": null, "created_by": null, "due_at": null, "started_at": "<time>", "completed_at": "<time>", "closed_at": "<time>", "linked_reading_id": "<rd:1>", "linked_annotation_id": null, "linked_punch_id": null, "linked_record_id": null, "parameter_key": "vibration", "labour_minutes": 0, "labour_notes": "", "source": "auto_oor", "created_at": "<time>", "updated_at": "<time>", "comments": [], "attachments": [], "labour": []}}]
["workorder.created", {"event": "workorder.created", "at": "<time>", "work_order": {"id": "<wo:6>", "title": "Out of range: P-101 vibration = 8.0", "description": "Auto-created from an out-of-range reading at 2026-11-22 07:00 (UTC).", "status": "open", "priority": "medium", "work_type": "corrective", "equipment_id": "eq_pump", "tag": "P-101", "site_id": null, "area_id": null, "assignee_id": null, "assignee": null, "created_by_id": null, "created_by": null, "due_at": null, "started_at": null, "completed_at": null, "closed_at": null, "linked_reading_id": "<rd:7>", "linked_annotation_id": null, "linked_punch_id": null, "linked_record_id": null, "parameter_key": "vibration", "labour_minutes": 0, "labour_notes": "", "source": "auto_oor", "created_at": "<time>", "updated_at": "<time>", "comments": [], "attachments": [], "labour": []}, "ts": "2026-11-22T07:00:00Z"}]
["ingest", "reading", null, {"created": 2, "skipped": 0, "source": "api"}]
["create", "work_order", "<wo:5>", {"title": "Out of range: P-101 vibration = 8.0"}]
["update", "work_order", "<wo:5>", {"from": "open", "to": "in_progress"}]
["update", "work_order", "<wo:5>", {"from": "in_progress", "to": "done"}]
["update", "work_order", "<wo:5>", {"from": "done", "to": "closed"}]
["ingest", "reading", null, {"created": 1, "skipped": 0, "source": "demo"}]
["create", "work_order", "<wo:6>", {"title": "Out of range: P-101 vibration = 8.0"}]
"""
RECORD_GOLDEN = """
["record.submitted", {"event": "record.submitted", "at": "<time>", "record_id": "rec_p101", "equipment_id": null, "status": "submitted", "revision": 3, "actor": "api"}]
["record.returned", {"event": "record.returned", "at": "<time>", "record_id": "rec_p101", "equipment_id": null, "status": "returned", "revision": 4, "actor": "api", "comment": "Recheck the guard"}]
["record.submitted", {"event": "record.submitted", "at": "<time>", "record_id": "rec_p101", "equipment_id": null, "status": "submitted", "revision": 5, "actor": "api"}]
["record.approved", {"event": "record.approved", "at": "<time>", "record_id": "rec_p101", "equipment_id": null, "status": "approved", "revision": 6, "actor": "api", "comment": "Verified on rounds"}]
["record.punch_closed", {"event": "record.punch_closed", "at": "<time>", "record_id": "rec_p101", "equipment_id": null, "status": "approved", "revision": 7, "actor": "api", "punch_id": "punch_guard", "description": "Replace coupling guard", "closed": "2026-11-27"}]
["record.submitted", "record", "rec_p101", {}]
["record.returned", "record", "rec_p101", {"comment": "Recheck the guard"}]
["record.submitted", "record", "rec_p101", {}]
["record.approved", "record", "rec_p101", {"comment": "Verified on rounds"}]
["record.signed", "record", "rec_p101", {"name": "api", "at": "<time>"}]
["record.punch_closed", "record", "rec_p101", {"punch_id": "punch_guard", "status": {"from": "Open", "to": "Closed"}, "punch_description": "Replace coupling guard", "closed": {"from": "", "to": "2026-11-27"}}]
["sync", "catalog", null, {"keys": ["records"]}]
"""
DOCUMENT_GOLDEN = """
["document.submitted", {"event": "document.submitted", "at": "<time>", "document_id": "<doc:1>", "title": "Valve checklist", "status": "in_review", "document_type": null, "equipment_id": null, "record_id": null, "work_order_id": null, "route_id": "<rt:2>", "version_id": "<dv:3>", "locked": false, "route_name": "Commissioning test sheet"}]
["document.step_approved", {"event": "document.step_approved", "at": "<time>", "document_id": "<doc:1>", "title": "Valve checklist", "status": "in_review", "document_type": null, "equipment_id": null, "record_id": null, "work_order_id": null, "route_id": "<rt:2>", "version_id": "<dv:3>", "locked": false, "step": {"id": "<dst:4>", "version_id": "<dv:3>", "sort_order": 0, "assignee_type": "role", "role_name": "supervisor", "user_id": null, "label": "Supervisor", "status": "approved", "actor_id": null, "actor_name": "api", "comment": null, "acted_at": "<time>"}, "next_label": "Admin"}]
["document.step_approved", {"event": "document.step_approved", "at": "<time>", "document_id": "<doc:1>", "title": "Valve checklist", "status": "approved", "document_type": null, "equipment_id": null, "record_id": null, "work_order_id": null, "route_id": "<rt:2>", "version_id": "<dv:3>", "locked": true, "step": {"id": "<dst:5>", "version_id": "<dv:3>", "sort_order": 1, "assignee_type": "role", "role_name": "admin", "user_id": null, "label": "Admin", "status": "approved", "actor_id": null, "actor_name": "api", "comment": null, "acted_at": "<time>"}}]
["document.approved", {"event": "document.approved", "at": "<time>", "document_id": "<doc:1>", "title": "Valve checklist", "status": "approved", "document_type": null, "equipment_id": null, "record_id": null, "work_order_id": null, "route_id": "<rt:2>", "version_id": "<dv:3>", "locked": true}]
["document.submitted", {"event": "document.submitted", "at": "<time>", "document_id": "<doc:6>", "title": "Pump checklist", "status": "in_review", "document_type": null, "equipment_id": null, "record_id": null, "work_order_id": null, "route_id": "<rt:2>", "version_id": "<dv:7>", "locked": false, "route_name": "Commissioning test sheet"}]
["document.returned", {"event": "document.returned", "at": "<time>", "document_id": "<doc:6>", "title": "Pump checklist", "status": "returned", "document_type": null, "equipment_id": null, "record_id": null, "work_order_id": null, "route_id": "<rt:2>", "version_id": "<dv:7>", "locked": false, "comment": "Revise section 2"}]
["document.submitted", {"event": "document.submitted", "at": "<time>", "document_id": "<doc:8>", "title": "Guard checklist", "status": "in_review", "document_type": null, "equipment_id": null, "record_id": null, "work_order_id": null, "route_id": "<rt:2>", "version_id": "<dv:9>", "locked": false, "route_name": "Commissioning test sheet"}]
["document.rejected", {"event": "document.rejected", "at": "<time>", "document_id": "<doc:8>", "title": "Guard checklist", "status": "rejected", "document_type": null, "equipment_id": null, "record_id": null, "work_order_id": null, "route_id": "<rt:2>", "version_id": "<dv:9>", "locked": false, "comment": "Wrong asset"}]
["create", "document", "<doc:1>", {"title": "Valve checklist"}]
["submit", "document", "<doc:1>", {"route_id": "<rt:2>"}]
["approve", "document", "<doc:1>", {"next": "Admin"}]
["approve", "document", "<doc:1>", {"final": true}]
["create", "document", "<doc:6>", {"title": "Pump checklist"}]
["submit", "document", "<doc:6>", {"route_id": "<rt:2>"}]
["return", "document", "<doc:6>", null]
["create", "document", "<doc:8>", {"title": "Guard checklist"}]
["submit", "document", "<doc:8>", {"route_id": "<rt:2>"}]
["reject", "document", "<doc:8>", null]
"""
HANDOVER_GOLDEN = """
["handover.reminder", {"handover_id": "<handover:1>", "version": 1, "site_id": "site_north", "area_id": "area_util", "outgoing_shift_id": "<shift:2>", "incoming_shift_id": "<shift:3>", "lead_user_id": null, "ends_at": "2026-11-22T08:10:00Z"}]
["handover.signed_off", {"handover_id": "<handover:1>", "version": 1, "site_id": "site_north", "area_id": "area_util", "outgoing_shift_id": "<shift:2>", "incoming_shift_id": "<shift:3>", "snapshot_sha256": "<hash>"}]
["handover.escalated", {"handover_id": "<handover:1>", "version": 1, "site_id": "site_north", "area_id": "area_util", "outgoing_shift_id": "<shift:2>", "incoming_shift_id": "<shift:3>", "role": "supervisor", "reason": "acknowledgement_overdue"}]
["handover.returned", {"handover_id": "<handover:1>", "version": 1, "site_id": "site_north", "area_id": "area_util", "outgoing_shift_id": "<shift:2>", "incoming_shift_id": "<shift:3>", "reason": "Clarify set point"}]
["handover.signed_off", {"handover_id": "<handover:4>", "version": 2, "site_id": "site_north", "area_id": "area_util", "outgoing_shift_id": "<shift:2>", "incoming_shift_id": "<shift:3>", "snapshot_sha256": "<hash>"}]
["handover.acknowledged", {"handover_id": "<handover:4>", "version": 2, "site_id": "site_north", "area_id": "area_util", "outgoing_shift_id": "<shift:2>", "incoming_shift_id": "<shift:3>", "unseen_count": 0}]
["handover.reminder_sent", "handover", "<handover:1>", {"lead_user_id": null, "ends_at": "2026-11-22T08:10:00Z"}]
["handover.opened", "handover", "<handover:1>", null]
["handover.summary_changed", "handover", "<handover:1>", {"current": "Monitor pump P-101"}]
["handover.signed_off", "handover", "<handover:1>", {"snapshot_sha256": "<hash>"}]
["shift.closed", "shift", "<shift:2>", null]
["shift.started", "shift", "<shift:3>", null]
["handover.escalated", "handover", "<handover:1>", {"role": "supervisor", "reason": "acknowledgement_overdue"}]
["handover.returned", "handover", "<handover:1>", {"reason": "Clarify set point", "draft_id": "<handover:4>"}]
["handover.summary_changed", "handover", "<handover:4>", {"current": "Recheck the pump set point"}]
["handover.signed_off", "handover", "<handover:4>", {"snapshot_sha256": "<hash>"}]
["shift.closed", "shift", "<shift:2>", null]
["handover.acknowledged", "handover", "<handover:4>", {"unseen_count": 0, "unseen_items": []}]
"""
