"""Validation, ordering and persistence for the installation-wide library."""

import re

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from logentra_server import service as core
from logentra_server.utils import uid, utcnow_iso

from .models import Code, Dimension, FailureCode


def audit(db, action, kind, identifier, actor, user_id, detail=None):
    core.audit(db, f"reliability_{action}", actor=actor, user_id=user_id,
               entity_type=f"reliability_{kind}", entity_id=identifier, detail=detail)


def _label(value):
    label = (value or "").strip()
    if not 1 <= len(label) <= 80:
        raise HTTPException(400, "Label must be 1 to 80 characters")
    return label


def _category(value):
    category = (value or "").strip()
    if len(category) > 80:
        raise HTTPException(400, "Equipment category must be at most 80 characters")
    return category or None


def _code(value):
    code = value.strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,31}", code):
        raise HTTPException(400, "Code must start with a letter and contain 2 to 32 letters, digits or underscores")
    return code


def lock_dimensions(db, keys):
    # All tree and uniqueness checks are serialized with other writes in this dimension.
    for key in sorted(keys):
        db.query(Dimension).filter(Dimension.key == key).update(
            {Dimension.active: Dimension.active}, synchronize_session=False,
        )


def _find(db, model, identifier, label):
    row = db.get(model, identifier)
    if row is None:
        raise HTTPException(404, f"{label} not found")
    return row


def dimensions(db):
    return [dimension_view(row) for row in db.query(Dimension).order_by(Dimension.sort_order, Dimension.key)]


def dimension_view(row):
    return {"key": row.key, "label": row.label, "required": bool(row.required), "active": bool(row.active),
            "sort_order": row.sort_order, "updated_at": row.updated_at}


def update_dimension(db, key, values, actor, user_id):
    lock_dimensions(db, [key])
    row = _find(db, Dimension, key, "Dimension")
    if "label" in values:
        values["label"] = _label(values["label"])
    for field, value in values.items():
        setattr(row, field, int(value) if isinstance(value, bool) else value)
    row.updated_at = utcnow_iso()
    audit(db, "dimension_updated", "dimension", key, actor, user_id, {"fields": list(values)})
    return dimension_view(row)


def code_view(row, children, parent_active):
    return {"id": row.id, "dimension_key": row.dimension_key, "parent_id": row.parent_id,
            "code": row.code, "label": row.label, "equipment_category": row.equipment_category,
            "active": bool(row.active), "sort_order": row.sort_order, "children": children,
            "selectable": bool(row.active and not children and (row.parent_id is None or parent_active))}


def list_codes(db, dimension=None, category=None, active=None):
    parent = aliased(Code)
    counts = (db.query(Code.parent_id.label("parent_id"), func.count().label("children"))
              .filter(Code.parent_id.is_not(None)).group_by(Code.parent_id).subquery())
    query = (db.query(Code, func.coalesce(counts.c.children, 0), parent.active)
             .outerjoin(counts, Code.id == counts.c.parent_id).outerjoin(parent, Code.parent_id == parent.id))
    if dimension:
        query = query.filter(Code.dimension_key == dimension)
    category = (category or "").strip().casefold()
    if active is not None:
        query = query.filter(Code.active == int(active))
    return [code_view(row, children, parent_active) for row, children, parent_active in
            query.order_by(Code.dimension_key, Code.sort_order, Code.code)
            if not category or not row.equipment_category or row.equipment_category.casefold() == category]


def _children(db, code_id):
    return db.query(func.count(Code.id)).filter(Code.parent_id == code_id).scalar()


def _parent(db, dimension, parent_id, code_id=None, children=0):
    if parent_id is None:
        return None
    parent = db.get(Code, parent_id)
    if (parent is None or parent.dimension_key != dimension or parent.parent_id is not None
            or parent.id == code_id or children):
        raise HTTPException(400, "Choose a top-level parent in the same dimension for a code without children")
    return parent


def create_code(db, values, actor, user_id, *, starter=False):
    dimension = values["dimension_key"]
    if not starter:
        lock_dimensions(db, [dimension])
    _find(db, Dimension, dimension, "Dimension")
    code = _code(values["code"])
    if db.query(Code.id).filter_by(dimension_key=dimension, code=code).first():
        raise HTTPException(409, "Code already exists in this dimension")
    parent = _parent(db, dimension, values.get("parent_id"))
    parent_id = parent.id if parent else None
    position = values.get("sort_order")
    if position is None:
        last = db.query(func.max(Code.sort_order)).filter_by(dimension_key=dimension, parent_id=parent_id).scalar()
        position = max(0, min(last + 1, 9999)) if last is not None else 0
    now = utcnow_iso()
    row = Code(id=uid("rel"), dimension_key=dimension, parent_id=parent_id, code=code,
               label=_label(values["label"]), equipment_category=_category(values.get("equipment_category")),
               active=int(values.get("active", True)), sort_order=position, created_at=now, updated_at=now)
    db.add(row)
    db.flush()
    if not starter:
        audit(db, "code_created", "code", row.id, actor, user_id)
    return code_view(row, 0, parent.active if parent else None)


def _locked_code(db, identifier):
    dimension = select(Code.dimension_key).where(Code.id == identifier).scalar_subquery()
    db.query(Dimension).filter(Dimension.key == dimension).update(
        {Dimension.active: Dimension.active}, synchronize_session=False,
    )
    return _find(db, Code, identifier, "Code")


def update_code(db, identifier, values, actor, user_id):
    row = _locked_code(db, identifier)
    children = _children(db, row.id)
    parent = _parent(db, row.dimension_key, values.get("parent_id", row.parent_id), row.id, children)
    for field, normalizer in (("label", _label), ("equipment_category", _category)):
        if field in values:
            values[field] = normalizer(values[field])
    for field, value in values.items():
        setattr(row, field, int(value) if isinstance(value, bool) else value)
    row.updated_at = utcnow_iso()
    audit(db, "code_updated", "code", row.id, actor, user_id, {"fields": list(values)})
    return code_view(row, children, parent.active if parent else None)


def code_usage(db, code_id) -> int:
    """Count saved failure records that reference this code."""
    return db.query(func.count()).select_from(FailureCode).filter_by(code_id=code_id).scalar()


def delete_code(db, identifier, actor, user_id):
    row = _locked_code(db, identifier)
    if _children(db, row.id):
        raise HTTPException(409, "Remove or move the child codes first")
    if code_usage(db, row.id):
        raise HTTPException(409, "This code is in use. Deactivate it instead")
    db.delete(row)
    audit(db, "code_deleted", "code", row.id, actor, user_id)
