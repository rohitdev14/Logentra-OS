"""Validation, queries and auditing for the spare parts catalog."""

import re
from unicodedata import category as unicode_category

from fastapi import HTTPException
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from logentra_server import authz
from logentra_server.models import Area, Site
from logentra_server.pagination import clamp_page, count_rows, page_result
from logentra_server.service import audit
from logentra_server.utils import uid, utcnow_iso

from .models import EquipmentPart, Movement, StockLevel, Part, Storeroom, Unit


def normalise_key(text):
    return " ".join(text.split()).upper()


def part_has_movements(db, part_id):
    return db.query(Movement.id).filter_by(part_id=part_id).first() is not None


def unit_has_movements(db, code):
    return db.query(Movement.id).join(Part).filter(Part.unit_code == code).first() is not None


def storeroom_has_balance(db, storeroom_id):
    return (
        db.query(StockLevel)
        .filter_by(storeroom_id=storeroom_id)
        .filter(StockLevel.on_hand_milli != 0)
        .first()
        is not None
    )


def _text(value, label, limit, *, required=False):
    text = (value or "").strip()
    if (required and not text) or len(text) > limit:
        bounds = f"1 to {limit}" if required else f"at most {limit}"
        raise HTTPException(400, f"{label} must contain {bounds} characters")
    return text or None


def _number(value, label, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise HTTPException(400, f"{label} must be an integer from {minimum} to {maximum}")
    return value


def _active(values):
    if "active" in values:
        values["active"] = int(values["active"])


def _view(row):
    result = {column.name: getattr(row, column.name) for column in row.__table__.columns}
    result["active"] = bool(result["active"])
    return result


def _part_view(part, unit):
    return {**_view(part), "unit_label": unit.label, "decimals": unit.decimals}


def _required(row, label):
    if row is None:
        raise HTTPException(404, f"{label} not found")
    return row


def _locked(db, query, column):
    if db.get_bind().dialect.name == "sqlite":
        # Upgrade to a write transaction before reading a row that may change.
        query.update({column: column}, synchronize_session=False)
    return query.with_for_update().first()


def _flush(db, duplicate):
    try:
        db.flush()
    except IntegrityError as error:
        code = getattr(error.orig, "sqlstate", None)
        if code == "23505" or getattr(error.orig, "sqlite_errorcode", None) in (1555, 2067):
            raise HTTPException(409, duplicate) from None
        raise


def _write(db, kind, row, values, principal, duplicate):
    creating = row not in db
    changes = {}
    for field, value in values.items():
        old = getattr(row, field)
        if old != value:
            if field == "active":
                changes[field] = {"from": bool(old) if old is not None else None, "to": bool(value)}
            elif field not in ("id", "created_at"):
                changes[field] = {"from": old, "to": value}
            setattr(row, field, value)
    if not creating and not changes:
        return row
    row.updated_at = utcnow_iso()
    db.add(row)
    _flush(db, duplicate)
    _audit(db, kind, row, principal, "created" if creating else "updated", changes)
    return row


def _audit(db, kind, row, principal, action, changes):
    entity = f"spares_{kind}"
    identifier = row.code if kind == "unit" else row.id
    audit(
        db,
        f"{entity}_{action}",
        actor=principal.actor,
        user_id=principal.user_id,
        entity_type=entity,
        entity_id=identifier,
        detail=changes,
    )


def units(db):
    return [_view(row) for row in db.query(Unit).order_by(Unit.sort_order, Unit.code)]


def save_unit(db, values, principal, code=None):
    values = dict(values)
    row = _required(_locked(db, db.query(Unit).filter_by(code=code), Unit.active), "Unit") if code else None
    if row is None:
        if not re.fullmatch(r"[a-z][a-z0-9]{0,11}", values["code"]):
            raise HTTPException(
                400,
                "Unit code must start with a lowercase letter and use up to 12 lowercase letters or digits",
            )
        values = {"decimals": 0, "active": True, "sort_order": 0, **values}
    if "label" in values:
        values["label"] = _text(values["label"], "Unit label", 40, required=True)
    if "decimals" in values:
        decimals = _number(values["decimals"], "Decimals", 0, 3)
        if row is not None and row.decimals != decimals and unit_has_movements(db, code):
            raise HTTPException(409, "Decimals cannot change once a part using this unit has movements")
    if "sort_order" in values:
        _number(values["sort_order"], "Sort order", -(2**31), 2**31 - 1)
    _active(values)
    return _view(_write(db, "unit", row or Unit(), values, principal, "Unit code already exists"))


def parts_query(db, *, principal=None, below_minimum=None, storeroom_id=None,
                equipment_id=None, q=None, category=None, unit=None, active=None):
    query = db.query(Part, Unit).join(Unit, Unit.code == Part.unit_code)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.filter(
            or_(
                *(
                    column.ilike(f"%{escaped}%", escape="\\")
                    for column in (
                        Part.part_number,
                        Part.name,
                        Part.manufacturer,
                        Part.manufacturer_part_number,
                    )
                )
            )
        )
    if category:
        query = query.filter(func.lower(Part.category) == func.lower(category))
    if unit:
        query = query.filter(Part.unit_code == unit)
    if active is not None:
        query = query.filter(Part.active == int(active))
    from . import ledger

    stock = ledger.scoped(db, principal, StockLevel)
    filtered = stock.filter(StockLevel.storeroom_id == storeroom_id) if storeroom_id else stock
    if storeroom_id:
        query = query.filter(Part.id.in_(filtered.with_entities(StockLevel.part_id)))
    if below_minimum is not None:
        query = query.filter(
            Part.id.in_(filtered.filter(ledger.below).with_entities(StockLevel.part_id)) == below_minimum
        )
    if equipment_id:
        from .whereused import require_equipment

        require_equipment(db, principal, equipment_id)
        query = query.filter(Part.id.in_(
            db.query(EquipmentPart.part_id).filter_by(equipment_id=equipment_id)
        ))
    return query, stock


def parts(db, *, page=1, page_size=50, **filters):
    from . import ledger

    query, stock = parts_query(db, **filters)
    page, page_size = clamp_page(page, page_size)
    page_size = min(page_size, 200)
    total = count_rows(query, Part.id)
    offset = (page - 1) * page_size
    if offset >= total:
        return page_result([], total, page, page_size)
    rows = query.order_by(Part.part_key).offset(offset).limit(page_size)
    items = {part.id: dict(_part_view(part, u), on_hand_total=0, below_minimum=False) for part, u in rows}
    for pid, amount, low in (
        stock.filter(StockLevel.part_id.in_(items.keys()))
        .with_entities(
            StockLevel.part_id, func.sum(StockLevel.on_hand_milli), func.count().filter(ledger.below)
        )
        .group_by(StockLevel.part_id)
    ):
        items[pid].update(on_hand_total=ledger.units(int(amount)), below_minimum=bool(low))
    return page_result(list(items.values()), total, page, page_size)


def get_part(db, identifier):
    part, unit = _required(
        db.query(Part, Unit).join(Unit, Unit.code == Part.unit_code).filter(Part.id == identifier).first(),
        "Part",
    )
    return _part_view(part, unit)


def save_part(db, values, principal, identifier=None, *, reserved_id=None):
    values = dict(values)
    row = (
        _required(_locked(db, db.query(Part).filter_by(id=identifier), Part.active), "Part")
        if identifier
        else None
    )
    if row is None:
        values = {"id": reserved_id or uid("part"), "active": True, "created_at": utcnow_iso(), **values}
    if "part_number" in values:
        if any(unicode_category(char) == "Cc" for char in values["part_number"]):
            raise HTTPException(400, "Part number cannot contain control characters")
        number = _text(values["part_number"], "Part number", 40, required=True)
        values["part_number"] = number
        values["part_key"] = normalise_key(number)
    for field, label, limit in (
        ("name", "Name", 120),
        ("description", "Description", 2000),
        ("category", "Category", 60),
        ("manufacturer", "Manufacturer", 80),
        ("manufacturer_part_number", "Manufacturer part number", 60),
    ):
        if field in values:
            values[field] = _text(values[field], label, limit, required=field == "name")
    if "unit_code" in values:
        values["unit_code"] = values["unit_code"].strip()
        unit = _locked(db, db.query(Unit).filter_by(code=values["unit_code"]), Unit.active)
        if unit is None or not unit.active:
            raise HTTPException(400, "Choose an active unit")
        if row is not None and unit.code != row.unit_code and part_has_movements(db, row.id):
            raise HTTPException(409, "The unit cannot change once the part has movements")
    else:
        unit = db.get(Unit, row.unit_code)
    _active(values)
    result = _write(db, "part", row or Part(), values, principal, "Part number already exists")
    return _part_view(result, unit)


def delete_part(db, identifier, principal):
    row = _required(_locked(db, db.query(Part).filter_by(id=identifier), Part.active), "Part")
    if part_has_movements(db, row.id):
        raise HTTPException(409, "Retire a part with movements instead of deleting it")
    _audit(
        db,
        "part",
        row,
        principal,
        "deleted",
        {key: {"from": value, "to": None} for key, value in _view(row).items() if key != "id"},
    )
    db.query(EquipmentPart).filter_by(part_id=identifier).delete()
    db.query(StockLevel).filter_by(part_id=identifier).delete()
    db.delete(row)
    db.flush()


def storerooms(db, principal, active=None):
    query = authz.scope_query(db.query(Storeroom), Storeroom, principal)
    if active is not None:
        query = query.filter(Storeroom.active == int(active))
    return [_view(row) for row in query.order_by(Storeroom.code)]


def save_storeroom(db, values, principal, identifier=None, *, reserved_id=None):
    values = dict(values)
    query = authz.scope_query(db.query(Storeroom), Storeroom, principal)
    row = (
        _required(_locked(db, query.filter_by(id=identifier), Storeroom.active), "Storeroom")
        if identifier
        else None
    )
    if row is None:
        values = {"id": reserved_id or uid("sto"), "active": True, "created_at": utcnow_iso(), **values}
        values["code"] = normalise_key(values["code"])
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,19}", values["code"]):
            raise HTTPException(
                400,
                "Storeroom code must use 1 to 20 letters, digits, underscores or hyphens and start with a letter or digit",
            )
    for field in ("site_id", "area_id"):
        if field in values:
            values[field] = (values[field] or "").strip() or None
    site_id = values.get("site_id", row.site_id if row is not None else None)
    area_id = values.get("area_id", row.area_id if row is not None else None)
    authz.require_location(principal, site_id, area_id)
    if site_id and db.get(Site, site_id) is None:
        raise HTTPException(400, "Choose an existing site")
    if area_id:
        area = db.get(Area, area_id)
        if not site_id or area is None or area.site_id != site_id:
            raise HTTPException(400, "Choose an area from the selected site")
    if "name" in values:
        values["name"] = _text(values["name"], "Storeroom name", 80, required=True)
    if "note" in values:
        values["note"] = _text(values["note"], "Note", 500)
    if row is not None and row.active and values.get("active") is False and storeroom_has_balance(db, row.id):
        raise HTTPException(409, "A storeroom with a balance cannot be deactivated")
    _active(values)
    return _view(
        _write(db, "storeroom", row or Storeroom(), values, principal, "Storeroom code already exists")
    )
