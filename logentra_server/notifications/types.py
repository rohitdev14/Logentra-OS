"""Module contracts and the core catalogue of notification facts."""

import re
from dataclasses import dataclass, replace
from typing import Callable

from sqlalchemy import func
from sqlalchemy.orm import Session

from logentra_server import domain_events as event
from logentra_server.models import Area, Document, Equipment, Reading, Record, User, WorkOrder
from logentra_server.shift_models import Handover

SECRET_ENV = re.compile(r"LOGENTRA_NOTIFY_[A-Z0-9_]{1,48}")


@dataclass(frozen=True, slots=True)
class Draft:
    subject: str
    facts: tuple[str, ...]
    dedupe_key: str
    link_path: str = ""
    severity: str = "info"
    site_id: str | None = None
    area_id: str | None = None
    assignee: str | None = None
    submitter: str | None = None
    escalation_role: str | None = None


@dataclass(frozen=True, slots=True)
class NotificationType:
    key: str
    title: str
    module: str
    events: tuple[type[event.DomainEvent], ...]
    permission: str
    build: Callable[[Session, event.DomainEvent], Draft | None]
    mandatory: bool = False
    throttle_seconds: int = 0

    def sample(self) -> Draft:
        return Draft(self.title, ("Equipment: P-101", "Area: Pump House"), self.key, "/?view=equipment")


@dataclass(frozen=True, slots=True)
class DigestSection:
    key: str
    title: str
    permission: str
    build: Callable[[Session, object, float], list[str]]


DAILY_DIGEST = NotificationType("digest.daily", "Daily summary", "core", (), "equipment.read",
                                lambda _db, _event: None)


def _open_work_orders(db, recipient, _now):
    if recipient.user is None:
        return []
    from logentra_server.workorders import OPENISH

    orders = recipient.scope(db.query(WorkOrder).filter(
        WorkOrder.assignee_id == recipient.user.id, WorkOrder.status.in_(OPENISH),
    ), WorkOrder)
    counts = orders.with_entities(WorkOrder.priority, func.count(), func.min(WorkOrder.due_at)).group_by(
        WorkOrder.priority
    ).all()
    if not counts:
        return []
    ranks = {"low": 0, "medium": 1, "high": 2, "urgent": 3}
    priority = max((priority for priority, _, _ in counts), key=lambda value: ranks.get(value, -1))
    due = min((due for _, _, due in counts if due), default=None)
    return [f"Open: {sum(count for _, count, _ in counts)}", f"Highest priority: {priority}",
            *([f"Oldest due date: {due[:10]}"] if due else [])]


CORE_SECTIONS = (DigestSection("workorders.open", "My open work orders", "workorders.read", _open_work_orders),)


@dataclass(frozen=True, slots=True)
class Message:
    subject: str
    body: str
    html: str
    facts: tuple[str, ...] = ()
    link: str = ""
    severity: str = "info"
    delivery_id: str = ""
    type_key: str = ""
    created_at: float = 0.0


@dataclass(frozen=True, slots=True)
class NotificationChannel:
    key: str
    title: str
    fields: tuple[dict, ...]
    validate: Callable[[dict], dict]
    destination: Callable[[User], str | None]
    send: Callable[..., None]
    missing_target: str = "Missing or invalid destination"
    config_secret_env: tuple[str, ...] = ()
    scope: str = "user"
    inline: Callable | None = None
    net: bool = False
    classify: Callable | None = None
    describe: Callable | None = None
    validate_secret: Callable | None = None
    secret_label: str = "Password"
    description: str = ""


def _label(value):
    text = re.sub(r"[\w.!#$%&'*+/=?^_`{|}~-]+@[\w.-]+\.[a-zA-Z]{2,}", "[contact removed]", value)
    return re.sub(r"(?<!\w)\+?\d(?:[ .()/-]*\d){9,14}(?!\w)", "[contact removed]", text)


label = _label


def _with_area(db, draft):
    area = db.get(Area, draft.area_id) if draft.area_id else None
    return replace(draft, facts=(*draft.facts, f"Area: {_label(area.name)}")) if area else draft


def _reading(db, evt):
    reading = db.get(Reading, evt.reading_id)
    if not reading:
        return None
    equipment = reading.equipment
    return _with_area(db, Draft(
        "Reading out of range",
        (f"Equipment: {_label(evt.tag)}", f"Parameter: {_label(evt.parameter_label or evt.parameter_key)}",
         f"Value: {reading.value:g}", f"Lower limit: {reading.limit_min}", f"Upper limit: {reading.limit_max}"),
        f"oor:{evt.equipment_id}:{evt.parameter_key}", "/?view=logbook", "warning",
        equipment.site_id, equipment.area_id,
    ))


def _order(db, evt):
    row = db.get(WorkOrder, evt.work_order_id)
    if not row:
        return None
    return _with_area(db, Draft("Work order", (f"Title: {_label(row.title)}", f"Status: {row.status}"),
                                f"workorder:{row.id}", "/?view=workorders", site_id=row.site_id,
                                area_id=row.area_id, assignee=row.assignee_id))


def _assigned(db, evt):
    if evt.user_id == evt.assignee_id:
        return None
    row = db.get(WorkOrder, evt.work_order_id)
    if row is None:
        return None
    equipment = db.get(Equipment, row.equipment_id) if row.equipment_id else None
    facts = [f"Title: {_label(row.title)}", f"Priority: {row.priority}"]
    if equipment:
        facts.append(f"Equipment: {_label(equipment.tag)}")
    if row.due_at:
        facts.append(f"Due date: {_label(row.due_at)}")
    return _with_area(db, Draft(
        "Work order assigned", tuple(facts), f"assigned:{row.id}:{evt.assignee_id}", "/?view=workorders",
        site_id=row.site_id, area_id=row.area_id, assignee=evt.assignee_id,
    ))


def _record(db, evt):
    row = db.get(Record, evt.record_id)
    if not row:
        return None
    equipment = db.get(Equipment, row.equipment_id) if row.equipment_id else None
    return _with_area(db, Draft("Record", (f"Title: {_label(row.template_name or 'Record')}", f"Status: {evt.status}"),
                                f"record:{row.id}", "/?view=records",
                                site_id=equipment.site_id if equipment else None,
                                area_id=equipment.area_id if equipment else None,
                                submitter=row.submitted_by_id or evt.user_id))


def _document(db, evt):
    row = db.get(Document, evt.document_id)
    if not row:
        return None
    return _with_area(db, Draft("Document", (f"Title: {_label(row.title)}", f"Status: {row.status}"),
                                f"document:{row.id}", "/?view=approvals", site_id=row.site_id, area_id=row.area_id,
                                submitter=row.submitted_by_id or evt.user_id))


def _handover(db, evt):
    row = db.get(Handover, evt.handover_id)
    if not row:
        return None
    return _with_area(db, Draft("Shift handover", (f"Status: {row.status}",), f"handover:{row.id}",
                                "/?view=handover", "warning", row.site_id, row.area_id,
                                assignee=evt.detail.get("lead_user_id"), escalation_role=evt.detail.get("role")))


def _type(event_class, title, permission, builder, **options):
    def build(db, evt):
        draft = builder(db, evt)
        return replace(draft, subject=title) if draft else None

    return NotificationType(event_class.webhook_event, title, "core", (event_class,), permission, build, **options)


CORE_TYPES = (
    DAILY_DIGEST,
    _type(event.ReadingOutOfRange, "Reading out of range", "readings.read", _reading, throttle_seconds=3600),
    _type(event.WorkOrderCreated, "Work order created", "workorders.read", _order),
    _type(event.WorkOrderClosed, "Work order closed", "workorders.read", _order),
    _type(event.WorkOrderAssigned, "Work order assigned", "workorders.read", _assigned),
    _type(event.RecordSubmitted, "Record submitted", "records.read", _record),
    _type(event.RecordApproved, "Record approved", "records.read", _record),
    _type(event.RecordReturned, "Record returned", "records.read", _record),
    _type(event.DocumentSubmitted, "Document submitted", "documents.read", _document),
    _type(event.DocumentApproved, "Document approved", "documents.read", _document),
    _type(event.DocumentReturned, "Document returned", "documents.read", _document),
    _type(event.HandoverReminderSent, "Handover reminder", "handover.act", _handover),
    _type(event.HandoverEscalated, "Handover escalated", "handover.act", _handover, mandatory=True),
)
