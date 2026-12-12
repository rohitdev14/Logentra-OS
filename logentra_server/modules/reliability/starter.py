"""Generic starter codes for a new library or the fictional demo."""

from logentra_server.models import WorkOrder

from . import failures, service
from .models import Code, Failure

STARTERS = {
    "problem": (
        ("MECHANICAL", "Mechanical", (("LEAK", "Leak"), ("VIBRATION", "Excessive vibration"),
                                      ("NOISE", "Abnormal noise"), ("SEIZED", "Seized or jammed"))),
        ("PROCESS", "Process", (("BLOCKAGE", "Blockage"), ("LOW_FLOW", "Loss of flow or pressure"),
                               ("OVERHEAT", "Overheating"))),
        ("ELECTRICAL", "Electrical and control", (("NO_START", "Fails to start"), ("ELEC_FAULT", "Electrical fault"),
                                                 ("SENSOR", "Control or sensor fault"))),
    ),
    "cause": (
        ("WEAR_CONDITION", "Wear and condition", (("WEAR", "Wear and tear"), ("CORROSION", "Corrosion"),
                                                  ("CONTAMINATION", "Contamination"))),
        ("INSTALL_USE", "Installation and use", (("INSTALL", "Installation error"), ("MISALIGN", "Misalignment"),
                                                 ("OPERATOR", "Operator error"), ("LUBE", "Lack of lubrication"))),
        ("POWER", "Power supply", ()),
        ("UNKNOWN", "Unknown", ()),
    ),
    "remedy": tuple((code, label, ()) for code, label in (
        ("ADJUSTED", "Adjusted"), ("CLEANED", "Cleaned"), ("LUBRICATED", "Lubricated"), ("REPAIRED", "Repaired"),
        ("REPLACED_PART", "Replaced part"), ("REPLACED_UNIT", "Replaced unit"),
        ("RESTARTED", "Restarted or reset"), ("NO_FAULT", "No fault found"),
    )),
}


def load_starter(db, actor="system", user_id=None):
    service.lock_dimensions(db, STARTERS)
    existing = {(row.dimension_key, row.code): row for row in
                db.query(Code).filter(Code.dimension_key.in_(STARTERS))}
    counts = {"created": 0, "skipped": 0}

    def add(dimension, code, label, parent_id=None):
        row = existing.get((dimension, code))
        if row is not None:
            counts["skipped"] += 1
            return row.id if row.parent_id is None else None
        counts["created"] += 1
        return service.create_code(
            db, {"dimension_key": dimension, "code": code, "label": label, "parent_id": parent_id},
            actor, user_id, starter=True,
        )["id"]

    for dimension, groups in STARTERS.items():
        for code, label, children in groups:
            parent = add(dimension, code, label)
            # Preserve a previously moved starter group by adding missing codes at the top level.
            for child, child_label in children:
                add(dimension, child, child_label, parent)
    service.audit(db, "starter_loaded", "library", "starter", actor, user_id, counts)
    return counts


def seed_demo(context):
    db = context.db
    load_starter(db, context.actor, context.user_id)
    samples = {
        "AHU-12 belt replacement close-out, photos filed": ("problem", "cause", "remedy"),
        "TK-03 level transmitter calibration accepted": (),
    }
    codes = {"problem": "NOISE", "cause": "WEAR", "remedy": "REPLACED_PART"}
    for order in db.query(WorkOrder).filter(WorkOrder.source == "demo", WorkOrder.title.in_(samples)):
        if failures.applies(order) and db.get(Failure, order.id) is None:
            dimensions = samples[order.title]
            category = (failures.equipment_category(db, order) or "").strip()
            active = {row["key"] for row in service.dimensions(db) if row["active"]}
            picks = {row["dimension_key"]: row["id"] for row in service.list_codes(db, category=category)
                     if row["dimension_key"] in dimensions and row["dimension_key"] in active
                     and row["selectable"] and (category or not row["equipment_category"])
                     and row["code"] == codes[row["dimension_key"]]}
            failures.save(db, order, {"is_failure": bool(dimensions), "failed_at": None, "restored_at": None,
                                      "codes": picks, "note": None},
                          context.actor, context.user_id, quiet=True)
