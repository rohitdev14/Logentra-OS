"""Inventory transactions. Callers own the transaction and commit."""

import re
from datetime import datetime, timezone, timedelta
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.dialects import postgresql, sqlite

from logentra_server import authz
from logentra_server.models import AuditLog, WorkOrder
from logentra_server.pagination import clamp_page, page_result
from logentra_server.service import audit
from logentra_server.utils import loads, uid, utcnow_iso
from .catalog import _required, _text, _flush
from .models import Movement, Part, Setting, StockLevel, Storeroom, Unit

REASONS = {"count", "damage", "loss", "found", "correction", "opening", "other"}


def milli(value, decimals, *, signed=False, zero=False):
    raw = str(value)
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", raw):
        raise HTTPException(400, "Enter a decimal quantity")
    number = Decimal(raw)
    if -number.as_tuple().exponent > min(3, decimals) or abs(number) > 1000000:
        raise HTTPException(400, f"Maximum 1,000,000 units and {decimals} decimal places")
    if (not zero and not number) or (not signed and number < 0):
        raise HTTPException(400, "Invalid quantity sign or zero")
    return int(number * 1000)


def units(value):
    if value is None:
        return None
    return value // 1000 if value % 1000 == 0 else value / 1000


def policy(db):
    row = db.get(Setting, "negative_stock")
    return row.value if row else "allow"


def change(db, principal, action, identifier, old, new):
    audit(
        db,
        "spares_" + action,
        actor=principal.actor,
        user_id=principal.user_id,
        entity_type="spares_stock",
        entity_id=identifier,
        detail={"from": old, "to": new},
    )


def insert(db, model, **values):
    dialect = sqlite if db.get_bind().dialect.name == "sqlite" else postgresql
    db.execute(dialect.insert(model).values(**values, updated_at=utcnow_iso()).on_conflict_do_nothing())


def configure(db, principal, value):
    insert(db, Setting, key="negative_stock", value="allow")
    row = db.query(Setting).filter_by(key="negative_stock").with_for_update().one()
    change(db, principal, "settings", row.key, row.value, value)
    row.value, row.updated_at = value, utcnow_iso()


def lock_inputs(db, principal, part_id, room_ids):
    # Serialize retries and absolute counts before checking the key or balance.
    # A zero-row UPDATE starts a SQLite write transaction even on a replay.
    if db.get_bind().dialect.name == "sqlite":
        db.query(Part).filter(False).update({Part.active: Part.active})
    part = _required(db.query(Part).filter_by(id=part_id).with_for_update().first(), "Part")
    unit = db.query(Unit).filter_by(code=part.unit_code).with_for_update(read=True).one()
    query = authz.scope_query(db.query(Storeroom), Storeroom, principal)
    rooms = {
        key: _required(query.filter_by(id=key).with_for_update(read=True).first(), "Storeroom")
        for key in sorted(set(room_ids))
    }
    return part, unit, rooms


def balance(db, pid, sid):
    insert(db, StockLevel, part_id=pid, storeroom_id=sid)
    return (
        db.query(StockLevel)
        .filter_by(part_id=pid, storeroom_id=sid)
        .populate_existing()
        .with_for_update()
        .one()
    )


def levels(db, principal, part_id, storeroom_id, **values):
    part, unit, rooms = lock_inputs(db, principal, part_id, [storeroom_id])
    row = balance(db, part_id, storeroom_id)
    before = stock_view(row, part, rooms[storeroom_id], unit)
    for key, column in (("minimum", "min_milli"), ("reorder_quantity", "reorder_milli")):
        if key in values:
            value = values[key]
            setattr(
                row, column, None if value is None else milli(value, unit.decimals, zero=key == "minimum")
            )
    row.updated_at = utcnow_iso()
    after = stock_view(row, part, rooms[storeroom_id], unit)
    change(db, principal, "levels", part_id, before, after)
    return after


def post(db, *, kind, part, storeroom, quantity_milli, principal, **fields):
    """Append one signed delta under the balance lock."""
    row = balance(db, part.id, storeroom.id)
    after = row.on_hand_milli + quantity_milli
    if not storeroom.active or (not part.active and (kind != "adjustment" or after != 0)):
        raise HTTPException(
            409, "Inactive storeroom or retired part. Retired stock may only be adjusted to zero."
        )
    if kind == "adjustment" and fields.get("reason") not in REASONS:
        raise HTTPException(400, "Choose an adjustment reason")
    if not quantity_milli:
        raise HTTPException(400, "Movement cannot be zero")
    if after < 0 and policy(db) == "block":
        raise HTTPException(409, f"Available quantity: {units(row.on_hand_milli)}")
    row.updated_at = utcnow_iso()
    movement = Movement(
        part_id=part.id,
        storeroom_id=storeroom.id,
        kind=kind,
        quantity_milli=quantity_milli,
        balance_after_milli=after,
        actor=principal.actor,
        user_id=principal.user_id,
        created_at=row.updated_at,
        **fields,
    )
    row.on_hand_milli = after
    db.add(movement)
    _flush(db, "Idempotency key already used")
    return movement


def result(rows):
    return dict(
        movements=[movement_view(row) for row in rows],
        balances={row.storeroom_id: units(row.balance_after_milli) for row in rows},
        negative=any(row.balance_after_milli < 0 for row in rows),
        unchanged=False,
    )


def move(
    db,
    principal,
    *,
    kind,
    part_id,
    storeroom_id,
    quantity,
    to_storeroom_id=None,
    reason=None,
    reference=None,
    note=None,
    idempotency_key=None,
    work_order_id=None,
):
    transfer = kind == "transfer"
    count = kind == "count"
    if transfer and (not to_storeroom_id or storeroom_id == to_storeroom_id):
        raise HTTPException(404, "Choose two different storerooms")
    if not transfer and to_storeroom_id is not None:
        raise HTTPException(400, "Destination requires transfer")
    ids = [storeroom_id, to_storeroom_id] if transfer else [storeroom_id]
    part, unit, rooms = lock_inputs(db, principal, part_id, ids)
    room = rooms[storeroom_id]
    amount = milli(quantity, unit.decimals, signed=kind == "adjustment", zero=count)
    if kind == "adjustment" and reason not in REASONS:
        raise HTTPException(400, "Choose an adjustment reason")
    if kind != "adjustment" and reason is not None:
        raise HTTPException(400, "Reason requires adjustment")
    if count:
        reason = "count"
    stored_kind = "transfer_out" if transfer else "adjustment" if count else kind
    order = None
    if work_order_id is not None:
        order = db.query(WorkOrder).filter_by(id=work_order_id).populate_existing().with_for_update().first()
        authz.require_object(db, principal, "work_order", _required(order, "Work order"), "edit")
    fingerprint = [kind, part_id, storeroom_id, amount]
    if idempotency_key is not None:
        if not idempotency_key.strip() or len(idempotency_key) > 80:
            raise HTTPException(400, "Key must contain 1 to 80 characters")
        if db.get_bind().dialect.name == "postgresql":
            # One key namespace across movements and unchanged counts.
            db.execute(select(func.pg_advisory_xact_lock(func.hashtext("spares:" + idempotency_key))))
        old = db.query(Movement).filter_by(idempotency_key=idempotency_key).first()
        if old:
            paired = (
                db.query(Movement).filter_by(transfer_id=old.transfer_id, kind="transfer_in").first()
                if old.transfer_id
                else None
            )
            original = (
                old.balance_after_milli
                if old.is_count
                else -old.quantity_milli
                if old.transfer_id or old.kind == "issue"
                else old.quantity_milli
            )
            if (
                old.kind,
                old.is_count,
                old.part_id,
                old.storeroom_id,
                paired and paired.storeroom_id,
                original,
                old.reason,
                old.work_order_id,
            ) != (stored_kind, count, part_id, storeroom_id, to_storeroom_id, amount, reason, work_order_id):
                raise HTTPException(409, "Key already used for a different movement")
            return result([old, paired] if paired else [old]), 200
        saved = (
            db.query(AuditLog)
            .filter_by(
                action="spares_idempotency", entity_type="spares_idempotency", entity_id=idempotency_key
            )
            .first()
        )
        if saved:
            detail = loads(saved.detail)
            if detail["request"] != fingerprint:
                raise HTTPException(409, "Key already used for a different movement")
            return detail["response"], 200
    if order is not None:
        if order.status == "closed":
            raise HTTPException(409, "Work order is closed")
        if not part.active or not room.active:
            raise HTTPException(409, "Part or storeroom is inactive")
        if kind == "return":
            available = (
                -db.query(func.coalesce(func.sum(Movement.quantity_milli), 0))
                .filter_by(work_order_id=order.id, part_id=part_id, storeroom_id=storeroom_id)
                .filter(Movement.kind.in_(("issue", "return")))
                .scalar()
            )
            if amount > available:
                raise HTTPException(409, f"Returnable quantity: {units(max(0, available))}")
        reference = order.id
    fields = dict(
        work_order_id=work_order_id,
        reference=_text(reference, "Reference", 80),
        note=_text(note, "Note", 500),
    )
    if count:
        if not part.active or not room.active:
            raise HTTPException(409, "Cannot count inactive stock")
        current = db.get(StockLevel, (part_id, storeroom_id), with_for_update=True)
        amount -= current.on_hand_milli if current else 0
        if not amount:
            response = dict(
                unchanged=True,
                negative=False,
                movements=[],
                balances={storeroom_id: units(current.on_hand_milli if current else 0)},
            )
            if idempotency_key is not None:
                audit(
                    db,
                    "spares_idempotency",
                    actor=principal.actor,
                    user_id=principal.user_id,
                    entity_type="spares_idempotency",
                    entity_id=idempotency_key,
                    detail={"request": fingerprint, "response": response},
                )
            return response, 201
    link = uid("trf") if transfer else None
    first = post(
        db,
        kind=stored_kind,
        part=part,
        storeroom=room,
        principal=principal,
        quantity_milli=-amount if transfer or kind == "issue" else amount,
        reason=reason,
        is_count=count,
        transfer_id=link,
        idempotency_key=idempotency_key,
        **fields,
    )
    rows = [first]
    if transfer:
        rows.append(
            post(
                db,
                kind="transfer_in",
                part=part,
                storeroom=rooms[to_storeroom_id],
                quantity_milli=amount,
                principal=principal,
                transfer_id=link,
                **fields,
            )
        )
    if stored_kind == "adjustment":
        change(
            db,
            principal,
            kind,
            str(first.id),
            units(first.balance_after_milli - amount),
            units(first.balance_after_milli),
        )
    return result(rows), 201


def movement_view(row):
    return {
        **{c.name: getattr(row, c.name) for c in Movement.__table__.columns},
        "quantity": units(row.quantity_milli),
        "balance_after": units(row.balance_after_milli),
    }


def stock_view(row, part, room, unit):
    return dict(
        part_id=part.id,
        part_number=part.part_number,
        name=part.name,
        unit=unit.code,
        decimals=unit.decimals,
        storeroom_id=room.id,
        storeroom_code=room.code,
        on_hand=units(row.on_hand_milli),
        minimum=units(row.min_milli),
        reorder_quantity=units(row.reorder_milli),
        below_minimum=row.min_milli is not None and row.on_hand_milli < row.min_milli,
        negative=row.on_hand_milli < 0,
    )


def scoped(db, principal, model, part_id=None, storeroom_id=None):
    query = (
        db.query(model, Part, Storeroom, Unit)
        .select_from(model)
        .join(Part)
        .join(Storeroom, Storeroom.id == model.storeroom_id)
        .join(Unit, Unit.code == Part.unit_code)
    )
    if part_id:
        query = query.filter(model.part_id == part_id)
    if storeroom_id:
        query = query.filter(model.storeroom_id == storeroom_id)
    return authz.scope_query(query, Storeroom, principal)


below = StockLevel.min_milli.isnot(None) & (StockLevel.on_hand_milli < StockLevel.min_milli)


def paginate(query, page, page_size, view):
    page, page_size = clamp_page(page, min(page_size, 200))
    total = query.order_by(None).count()
    offset = (page - 1) * page_size
    rows = [] if offset >= total else [view(*row) for row in query.offset(offset).limit(page_size)]
    return page_result(rows, total, page, page_size)


def stock_query(db, principal, part_id, storeroom_id, q, below_minimum):
    query = scoped(db, principal, StockLevel, part_id, storeroom_id)
    if below_minimum is not None:
        query = query.filter(below == below_minimum)
    if q:
        query = query.filter(
            or_(Part.name.icontains(q, autoescape=True), Part.part_number.icontains(q, autoescape=True))
        )
    return query.order_by(Part.part_key, Storeroom.code)


def stock(db, principal, part_id, storeroom_id, q, below_minimum, page, page_size):
    query = stock_query(db, principal, part_id, storeroom_id, q, below_minimum)
    return paginate(query, page, page_size, stock_view)


def history_query(db, principal, part_id, storeroom_id, kind, start, end, work_order_id=None):
    query = scoped(db, principal, Movement, part_id, storeroom_id)
    if work_order_id:
        query = query.filter(Movement.work_order_id == work_order_id)
    if kind:
        query = query.filter(Movement.kind == kind)
    for upper, raw in ((False, start), (True, end)):
        if not raw:
            continue
        try:
            stamp = datetime.fromisoformat(raw)
            stamp = stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp
            if upper and len(raw) == 10:
                stamp += timedelta(days=1)
                query = query.filter(Movement.created_at < stamp.strftime("%Y-%m-%dT%H:%M:%SZ"))
                continue
        except (ValueError, OverflowError):
            raise HTTPException(400, "Invalid UTC date") from None
        value = stamp.strftime("%Y-%m-%dT%H:%M:%SZ")
        query = query.filter(Movement.created_at >= value if not upper else Movement.created_at <= value)

    return query.order_by(Movement.id.desc())


def history(db, principal, part_id, storeroom_id, kind, start, end, page, page_size, work_order_id=None):
    query = history_query(db, principal, part_id, storeroom_id, kind, start, end, work_order_id)

    def view(row, part, room, unit):
        return dict(
            **movement_view(row),
            part_number=part.part_number,
            name=part.name,
            storeroom_code=room.code,
            storeroom_name=room.name,
            unit=unit.code,
            decimals=unit.decimals,
        )

    return paginate(query, page, page_size, view)


def integrity(db, principal=None):
    # Lock parents in posting order before reading sums for a rebuild.
    if principal:
        if db.get_bind().dialect.name == "sqlite":
            db.query(Part).filter(False).update({Part.active: Part.active})
        db.query(Part.id).order_by(Part.id).with_for_update().all()
    sums = (
        db.query(
            Movement.part_id,
            Movement.storeroom_id,
            func.sum(Movement.quantity_milli).label("amount"),
            func.max(Movement.id).label("last"),
        )
        .group_by(Movement.part_id, Movement.storeroom_id)
        .subquery()
    )
    keys = (
        select(StockLevel.part_id, StockLevel.storeroom_id)
        .union(select(sums.c.part_id, sums.c.storeroom_id))
        .subquery()
    )
    rows = db.query(
        keys.c.part_id,
        keys.c.storeroom_id,
        StockLevel.on_hand_milli,
        sums.c.amount,
        Movement.balance_after_milli,
    ).select_from(keys)
    for table in (StockLevel.__table__, sums):
        rows = rows.outerjoin(
            table, (table.c.part_id == keys.c.part_id) & (table.c.storeroom_id == keys.c.storeroom_id)
        )
    differences = []
    repairs = []
    for pid, sid, actual, total, last in rows.outerjoin(Movement, Movement.id == sums.c.last).all():
        total = int(total or 0)
        diff = dict(
            part_id=pid, storeroom_id=sid, on_hand_milli=actual, sum_milli=total, balance_after_milli=last
        )
        if principal and actual != total:
            balance(db, pid, sid).on_hand_milli = total
            repairs.append(diff)
            diff = {**diff, "on_hand_milli": total}
        if diff["on_hand_milli"] != total or (last is not None and last != total):
            differences.append(diff)
    if principal:
        change(
            db,
            principal,
            "rebuild",
            "all",
            repairs,
            [{**entry, "on_hand_milli": entry["sum_milli"]} for entry in repairs],
        )
    return dict(ok=not differences, differences=differences, repaired=len(repairs))
