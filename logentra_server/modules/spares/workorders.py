"""Work-order views derived from the stock ledger."""

from sqlalchemy import case, func

from logentra_server import authz
from logentra_server.models import WorkOrder
from logentra_server.work_order_extensions import WorkOrderExtension

from . import ledger
from .models import Movement, Part, Storeroom, Unit

KINDS = ("issue", "return")
EDIT_PERMISSIONS = ("workorders.create", "workorders.assign")


def grouped(db, ids):
    return (
        db.query(
            Movement.work_order_id,
            Part.id,
            Part.part_number,
            Part.name,
            Unit.code,
            Unit.decimals,
            Storeroom.id,
            Storeroom.code,
            -func.sum(case((Movement.kind == "issue", Movement.quantity_milli), else_=0)),
            func.sum(case((Movement.kind == "return", Movement.quantity_milli), else_=0)),
        )
        .select_from(Movement)
        .join(Part)
        .join(Unit, Part.unit_code == Unit.code)
        .join(Storeroom)
        .filter(Movement.work_order_id.in_(ids), Movement.kind.in_(KINDS))
        .group_by(
            Movement.work_order_id,
            Part.id,
            Part.part_number,
            Part.name,
            Unit.code,
            Unit.decimals,
            Storeroom.id,
            Storeroom.code,
        )
        .having(func.sum(Movement.quantity_milli) != 0)
        .order_by(Part.part_number, Storeroom.code)
    )


def parts_payload(db, orders):
    payload = {order.id: [] for order in orders}
    if payload:
        for wid, pid, number, name, unit, _, sid, room, issued, returned in grouped(db, payload.keys()):
            payload[wid].append(
                dict(
                    part_id=pid,
                    part_number=number,
                    name=name,
                    unit=unit,
                    storeroom_id=sid,
                    storeroom=room,
                    quantity=ledger.units(int(issued - returned)),
                )
            )
    return payload


EXTENSION = WorkOrderExtension("spares.parts", "Parts", "spares.read", payload=parts_payload)


def detail(db, principal, wid):
    order = authz.require_object(db, principal, "work_order", wid, "access")
    locked = order.status == "closed"
    can_issue = (
        not locked and principal.can("spares.issue") and any(principal.can(p) for p in EDIT_PERMISSIONS)
    )
    items = [
        dict(
            part_id=pid,
            part_number=number,
            name=name,
            unit=unit,
            decimals=decimals,
            storeroom_id=sid,
            storeroom_code=room,
            issued=ledger.units(int(issued)),
            returned=ledger.units(int(returned)),
            net=ledger.units(int(issued - returned)),
        )
        for _, pid, number, name, unit, decimals, sid, room, issued, returned in grouped(db, [wid])
    ]
    history = db.query(Movement).filter_by(work_order_id=wid).filter(Movement.kind.in_(KINDS))
    suggestions = []
    if order.equipment_id and can_issue:
        suggestions = [
            pid
            for (pid,) in db.query(Part.id)
            .select_from(Movement)
            .join(Part)
            .join(WorkOrder)
            .filter(
                WorkOrder.equipment_id == order.equipment_id,
                WorkOrder.id != wid,
                Movement.kind == "issue",
                Part.active == 1,
            )
            .group_by(Part.id)
            .order_by(func.sum(Movement.quantity_milli), Part.id)
            .limit(10)
        ]
    return dict(
        work_order_id=wid,
        status=order.status,
        locked=locked,
        can_issue=can_issue,
        items=items,
        history=[ledger.movement_view(row) for row in history.order_by(Movement.id.desc())],
        suggestions=suggestions,
    )
