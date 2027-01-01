"""Part-to-equipment links and scope checks."""

from sqlalchemy import select

from logentra_server import authz
from logentra_server.models import Equipment, EquipmentFieldValue, FieldDefinition
from logentra_server.service import audit
from logentra_server.utils import utcnow_iso

from .catalog import _locked, _required, _text
from .models import EquipmentPart, Part


def require_equipment(db, principal, equipment_id):
    return authz.require_object(db, principal, "equipment", equipment_id, "access")


def linked_parts(db, equipment_id):
    return (
        db.query(Part, EquipmentPart)
        .join(EquipmentPart, EquipmentPart.part_id == Part.id)
        .filter(EquipmentPart.equipment_id == equipment_id)
        .order_by(Part.part_key)
    )


def parts(db, principal, equipment_id):
    require_equipment(db, principal, equipment_id)
    return [_part_view(part, link) for part, link in linked_parts(db, equipment_id)]


def _part_view(part, link):
    return dict(
        part_id=part.id,
        part_number=part.part_number,
        name=part.name,
        unit=part.unit_code,
        active=bool(part.active),
        note=link.note,
    )


def equipment(db, principal, part_id):
    _required(db.get(Part, part_id), "Part")
    name = (
        select(EquipmentFieldValue.value)
        .join(FieldDefinition)
        .where(
            EquipmentFieldValue.equipment_id == Equipment.id,
            FieldDefinition.key == "name",
        )
        .correlate(Equipment)
        .scalar_subquery()
    )
    query = (
        db.query(Equipment, name, EquipmentPart.note)
        .select_from(Equipment)
        .join(EquipmentPart, EquipmentPart.equipment_id == Equipment.id)
        .filter(EquipmentPart.part_id == part_id)
    )
    result = []
    for row, label, note in authz.scope_query(query, Equipment, principal).order_by(
        Equipment.tag, Equipment.id
    ):
        authz.require_object(db, principal, "equipment", row, "access")
        result.append(
            dict(equipment_id=row.id, tag=row.tag, name=label or row.tag, note=note)
        )
    return result


def _lock_equipment(db, principal, equipment_id):
    equipment = (
        db.query(Equipment)
        .filter_by(id=equipment_id)
        .with_for_update(read=True)
        .first()
    )
    return authz.require_object(db, principal, "equipment", equipment, "access")


def _audit(db, principal, equipment_id, part_id, action, before, after):
    audit(
        db,
        "spares_link_" + action,
        actor=principal.actor,
        user_id=principal.user_id,
        entity_type="spares_link",
        entity_id=f"{equipment_id}:{part_id}",
        detail={"from": before, "to": after},
    )


def put(db, principal, equipment_id, part_id, note, *, preserve=False):
    # The part lock also serializes links with catalog deletion.
    part = _required(
        _locked(db, db.query(Part).filter_by(id=part_id), Part.active), "Part"
    )
    _lock_equipment(db, principal, equipment_id)
    note = _text(note, "Note", 500)
    link = db.get(EquipmentPart, (equipment_id, part_id))
    if link is None:
        stamp = utcnow_iso()
        link = EquipmentPart(
            equipment_id=equipment_id,
            part_id=part_id,
            note=note,
            created_at=stamp,
            updated_at=stamp,
        )
        db.add(link)
        _audit(db, principal, equipment_id, part_id, "created", None, {"note": note})
    elif link.note != note and not preserve:
        _audit(
            db,
            principal,
            equipment_id,
            part_id,
            "updated",
            {"note": link.note},
            {"note": note},
        )
        link.note, link.updated_at = note, utcnow_iso()
    return dict(_part_view(part, link), equipment_id=equipment_id)


def delete(db, principal, equipment_id, part_id):
    _required(_locked(db, db.query(Part).filter_by(id=part_id), Part.active), "Part")
    _lock_equipment(db, principal, equipment_id)
    link = _required(
        db.get(EquipmentPart, (equipment_id, part_id)), "Equipment part link"
    )
    _audit(db, principal, equipment_id, part_id, "deleted", {"note": link.note}, None)
    db.delete(link)
