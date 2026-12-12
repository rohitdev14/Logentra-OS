"""Generic starter codes for a new library or the fictional demo."""

from . import service
from .models import Code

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
    load_starter(context.db, context.actor, context.user_id)
