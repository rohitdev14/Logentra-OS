"""Core reactions to events in the caller's session."""

from logentra_server import events, sitetime, workorders
from logentra_server.bus import EventBus
from logentra_server.domain_events import (
    DocumentEvent, DomainEvent, HandoverEvent, ReadingOutOfRange, RecordEvent,
    RecordPunchClosed, RecordStatusChanged, WorkOrderCreated, WorkOrderEvent,
)
from logentra_server.models import Document, Reading, WorkOrder
from logentra_server.shift_models import Handover


def _work_order_payload(db, event: WorkOrderEvent):
    order = db.get(WorkOrder, event.work_order_id)
    payload = {"event": event.webhook_event, "at": event.at, "work_order": workorders.to_dict(order, db, detail=True)}
    if isinstance(event, WorkOrderCreated) and event.reading_ts:
        payload["ts"] = sitetime.utc_iso_z(event.reading_ts)
    return payload


def _record_payload(event: RecordEvent):
    payload = {
        "event": event.webhook_event, "at": event.at, "record_id": event.record_id,
        "equipment_id": event.equipment_id, "status": event.status, "revision": event.revision,
        "actor": event.actor_name,
    }
    if isinstance(event, RecordStatusChanged) and event.comment:
        payload["comment"] = event.comment
    if isinstance(event, RecordPunchClosed):
        payload.update(punch_id=event.punch_id, description=event.description, closed=event.closed)
    return payload


def _document_payload(doc: Document, event: DocumentEvent):
    return {
        "event": event.webhook_event,
        "at": event.at,
        "document_id": doc.id,
        "title": doc.title,
        "status": doc.status,
        "document_type": doc.document_type,
        "equipment_id": doc.equipment_id,
        "record_id": doc.record_id,
        "work_order_id": doc.work_order_id,
        "route_id": doc.route_id,
        "version_id": doc.current_version_id,
        "locked": bool(doc.locked),
        **event.extra,
    }


def _handover_payload(handover: Handover, event: HandoverEvent):
    return {
        "handover_id": handover.id, "version": handover.version, "site_id": handover.site_id,
        "area_id": handover.area_id, "outgoing_shift_id": handover.outgoing_shift_id,
        "incoming_shift_id": handover.incoming_shift_id, **event.detail,
    }


def _webhook_outbox(db, event: DomainEvent):
    name = event.webhook_event
    if name is None or event.quiet:
        return None
    if isinstance(event, ReadingOutOfRange):
        payload = events.oor_payload(db.get(Reading, event.reading_id), event.tag, event.parameter_label)
    elif isinstance(event, WorkOrderEvent):
        payload = _work_order_payload(db, event)
    elif isinstance(event, RecordEvent):
        payload = _record_payload(event)
    elif isinstance(event, DocumentEvent):
        payload = _document_payload(db.get(Document, event.document_id), event)
    elif isinstance(event, HandoverEvent):
        payload = _handover_payload(db.get(Handover, event.handover_id), event)
    else:
        raise TypeError(f"No webhook payload builder for {type(event).__name__}")
    return events.enqueue(db, name, payload)


def _auto_work_order(db, event: ReadingOutOfRange):
    order = workorders.maybe_auto_create(db, db.get(Reading, event.reading_id), event.tag, event.parameter_label)
    return order.id if order else None


def register_core(bus: EventBus) -> None:
    from logentra_server.notifications import fanout, registry

    registry()
    bus.subscribe(DomainEvent, _webhook_outbox, name="webhooks.outbox")
    bus.subscribe(ReadingOutOfRange, _auto_work_order, name="workorders.auto_from_out_of_range")
    bus.subscribe(DomainEvent, fanout, name="notifications.fanout")
