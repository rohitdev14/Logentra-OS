"""Failure record persistence, resolution and work-order extension hooks."""

from collections import defaultdict
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import exists

from logentra_server import authz
from logentra_server.bus import get_bus
from logentra_server.models import EquipmentFieldValue, FieldDefinition, WorkOrder
from logentra_server.utils import utcnow_iso
from logentra_server.work_order_extensions import Requirement, WorkOrderExtension

from . import metrics, service
from .events import FailureRecorded
from .models import Code, Dimension, Failure, FailureCode, Setting

PANEL = "reliability.failure"


def _instant(value):
    try:
        result = datetime.fromisoformat(value)
        if result.tzinfo is None:
            raise ValueError
        return result.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, "Enter an ISO timestamp with a time zone") from None


def _require_at(value):
    if value not in ("off", "done", "closed"):
        raise HTTPException(400, "Choose off, done or closed")
    return value


REPEAT_DEFAULTS = {"repeat_failure_count": 3, "repeat_failure_days": 30}


def _bounded_integer(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise HTTPException(400, f"Enter an integer from {minimum} to {maximum}")
    return value


SETTING_VALIDATORS = {
    "require_at": _require_at,
    "tracking_start": _instant,
    "repeat_failure_count": lambda value: _bounded_integer(value, 2, 50),
    "repeat_failure_days": lambda value: _bounded_integer(value, 1, 365),
}


def settings(db):
    stored = dict(db.query(Setting.key, Setting.value).filter(Setting.key.in_(SETTING_VALIDATORS)))
    for key in REPEAT_DEFAULTS.keys() & stored.keys():
        stored[key] = int(stored[key])
    return {**REPEAT_DEFAULTS, **stored}


def update_settings(db, values, actor, user_id):
    validated = {key: SETTING_VALIDATORS[key](value) for key, value in values.items()}
    # Serialize settings changes even when a sparse threshold row does not exist yet.
    db.query(Setting).filter_by(key="require_at").update({Setting.value: Setting.value}, synchronize_session=False)
    rows = {row.key: row for row in db.query(Setting).filter(Setting.key.in_(validated))}
    changes = {}
    for key, value in validated.items():
        row = rows.get(key)
        previous = REPEAT_DEFAULTS.get(key) if row is None else row.value
        if key in REPEAT_DEFAULTS and row is not None:
            previous = int(previous)
        if row is None or previous != value:
            changes[key] = {"from": previous, "to": value}
        if row is None:
            db.add(Setting(key=key, value=str(value), updated_at=utcnow_iso()))
        elif previous != value:
            row.value = str(value)
            row.updated_at = utcnow_iso()
    if changes:
        service.audit(db, "settings_updated", "settings", "settings", actor, user_id, changes)
    db.flush()
    return settings(db)


def applies(order):
    return order.work_type == "corrective" and bool(order.equipment_id)


def equipment_category(db, order):
    return db.query(EquipmentFieldValue.value).join(
        FieldDefinition, FieldDefinition.id == EquipmentFieldValue.field_id,
    ).filter(EquipmentFieldValue.equipment_id == order.equipment_id, FieldDefinition.key == "category").scalar()


def _resolve(order, record, codes, require_at):
    failed = record.failed_at if record else None
    restored = record.restored_at if record else None
    return {
        "is_failure": bool(record.is_failure) if record and record.is_failure is not None else None,
        "failed_at": failed, "restored_at": restored,
        "failed_at_effective": failed or order.created_at,
        "restored_at_effective": restored or (order.completed_at if order.status in ("done", "closed") else None),
        "kind": record.kind if record else "failure", "codes": codes, "require_at": require_at,
    }


def as_metric_record(order, row):
    def epoch(value):
        instant = datetime.fromisoformat(value)
        return instant.replace(tzinfo=instant.tzinfo or timezone.utc).timestamp()

    resolved = _resolve(order, row, {}, None)
    failed, restored = resolved["failed_at_effective"], resolved["restored_at_effective"]
    return metrics.Record(epoch(failed), epoch(restored) if restored else None,
                          corrective=order.work_type == "corrective", linked=bool(order.equipment_id),
                          is_failure=resolved["is_failure"], kind=row.kind)


def _batch(db, orders):
    ids = [order.id for order in orders]
    records = {row.work_order_id: row for row in db.query(Failure).filter(Failure.work_order_id.in_(ids))}
    codes = defaultdict(dict)
    for order_id, dimension, code in db.query(FailureCode.work_order_id, FailureCode.dimension_key, Code).join(
        Code, Code.id == FailureCode.code_id,
    ).filter(FailureCode.work_order_id.in_(ids)):
        codes[order_id][dimension] = {"id": code.id, "code": code.code, "label": code.label}
    require_at = db.get(Setting, "require_at").value
    return records, {order.id: _resolve(order, records.get(order.id), codes[order.id], require_at) for order in orders}


def payload(db, orders):
    return _batch(db, orders)[1]


def detail(db, order):
    records, result = _batch(db, [order])
    record = records.get(order.id)
    return {**result[order.id], "note": record.note if record else None,
            "equipment_category": equipment_category(db, order), "dimensions": service.dimensions(db)}


def _before(restored, failed):
    def instant(value):
        parsed = datetime.fromisoformat(value)
        return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc)

    return bool(restored and failed and instant(restored) < instant(failed))


def _validate_codes(db, selected, existing, equipment_category):
    service.lock_dimensions(db, selected)
    parent = Code.__table__.alias("parent_code")
    children = Code.__table__.alias("child_code")
    has_children = exists().where(children.c.parent_id == Code.id)
    candidates = {
        code.dimension_key: (code, dimension.active, parent_active, grouped)
        for code, dimension, parent_active, grouped in db.query(Code, Dimension, parent.c.active, has_children)
        .join(Dimension, Code.dimension_key == Dimension.key).outerjoin(parent, Code.parent_id == parent.c.id)
        .filter(Code.id.in_(selected.values()), Code.dimension_key.in_(selected))
        if selected[code.dimension_key] == code.id
    }
    for dimension, code_id in selected.items():
        candidate = candidates.get(dimension)
        if candidate is None:
            raise HTTPException(400, "Choose a valid code for each dimension")
        code, active, parent_active, grouped = candidate
        retain = existing.get(dimension) == code_id
        inactive = not active or not code.active or (code.parent_id is not None and not parent_active)
        matches = not code.equipment_category or code.equipment_category.casefold() == (equipment_category or "").strip().casefold()
        if grouped or not matches or (inactive and not retain):
            raise HTTPException(400, "Choose a selectable code for the equipment category")


def save(db, order, values, actor, user_id, *, quiet=False, principal=None):
    if not applies(order):
        raise HTTPException(400, "Failure details require a corrective work order with equipment")
    # Lock the order so two replaces cannot both create a record or emit the same event.
    if not db.query(WorkOrder).filter_by(id=order.id).update({WorkOrder.id: WorkOrder.id}, synchronize_session=False):
        raise HTTPException(404, "Work order not found")
    db.refresh(order)
    if principal is not None:
        authz.require_object(db, principal, "work_order", order, "edit")
    if not applies(order):
        raise HTTPException(400, "Failure details require a corrective work order with equipment")
    selected = {key: value for key, value in values["codes"].items() if value is not None}
    if selected and values["is_failure"] is not True:
        raise HTTPException(400, "Codes require a Yes answer")
    answer = values["is_failure"]
    incoming = {"is_failure": int(answer) if answer is not None else None, "kind": "failure",
                "note": values["note"] or None}
    for field in ("failed_at", "restored_at"):
        incoming[field] = _instant(values[field]) if (values[field] or "").strip() else None
    row = db.get(Failure, order.id)
    previous_yes = bool(row and row.is_failure)
    links = {link.dimension_key: link for link in db.query(FailureCode).filter_by(work_order_id=order.id)}
    old_codes = {key: link.code_id for key, link in links.items()}
    if _before(incoming["restored_at"] or (order.completed_at if order.status in ("done", "closed") else None),
               incoming["failed_at"] or order.created_at):
        raise HTTPException(400, "Restored time cannot be before failed time")
    if selected:
        _validate_codes(db, selected, old_codes, equipment_category(db, order))
    changed = [key for key, value in incoming.items() if not row or getattr(row, key) != value]
    if old_codes != selected:
        changed.append("codes")
    if changed:
        now = utcnow_iso()
        if row is None:
            row = Failure(work_order_id=order.id, created_at=now)
            db.add(row)
        for key, value in incoming.items():
            setattr(row, key, value)
        row.updated_at, row.updated_by_id = now, user_id
        db.flush()
        for key in links.keys() - selected.keys():
            db.delete(links[key])
        for key, code_id in selected.items():
            if key in links:
                links[key].code_id = code_id
            else:
                db.add(FailureCode(work_order_id=order.id, dimension_key=key, code_id=code_id))
        service.audit(db, "failure_saved", "failure", order.id, actor, user_id, {"fields": changed})
        db.flush()
        if answer is True and not previous_yes:
            get_bus().publish(db, FailureRecorded(order.id, order.equipment_id, incoming["failed_at"] or order.created_at,
                                                  actor=actor, user_id=user_id, quiet=quiet))
    return detail(db, order)


def guard(db, order, transition, principal):
    require_at = db.get(Setting, "require_at").value
    if require_at == "off" or (require_at == "closed" and transition.to_status != "closed"):
        return []
    if require_at == "done" and (transition.to_status not in ("done", "closed")
                                 or transition.from_status in ("done", "closed")):
        return []
    record = db.get(Failure, order.id)
    if record is None or record.is_failure is None:
        return [Requirement("reliability.failure_answer",
                            "Record whether the equipment stopped or lost its function", PANEL)]
    if not record.is_failure:
        return []
    selected = {key for key, in db.query(FailureCode.dimension_key).filter_by(work_order_id=order.id)}
    missing = [Requirement(f"reliability.code_{row.key}", f"Choose a {row.label.lower()} code", PANEL)
               for row in db.query(Dimension).filter_by(active=1, required=1).order_by(Dimension.sort_order, Dimension.key)
               if row.key not in selected]
    if _before(record.restored_at, record.failed_at or order.created_at):
        missing.append(Requirement("reliability.restore_order", "Restored time cannot be before failed time", PANEL))
    return missing


EXTENSION = WorkOrderExtension(PANEL, "Failure", "reliability.record", applies=applies, guard=guard, payload=payload)
