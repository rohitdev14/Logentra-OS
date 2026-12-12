"""Generic starter codes for a new library or the fictional demo."""

from datetime import datetime, timedelta, timezone

from logentra_server.models import Equipment, WorkOrder
from logentra_server.workorders import create_work_order

from . import failures, service
from .models import Code, Failure, Setting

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
    _seed_history(context)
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


def _seed_history(context):
    db = context.db
    now = datetime.now(timezone.utc).replace(microsecond=0)
    earliest = now - timedelta(days=60)
    tracking = db.get(Setting, "tracking_start")
    # The demo replaces the dataset. Move the initial tracking boundary back
    # with the fictional equipment history while preserving a manually set date.
    initial_setting = tracking.value == tracking.updated_at
    demo_mode = getattr(db.info.get("notification_settings"), "demo_mode", False)
    if (demo_mode or initial_setting) and datetime.fromisoformat(tracking.value) > earliest:
        tracking.value = earliest.isoformat().replace("+00:00", "Z")
        tracking.updated_at = tracking.value
    active = {row["key"] for row in service.dimensions(db) if row["active"]}
    samples = (
        ("p101-seal", "eq_p101", "P-101 seal leak repaired", 53, 6, "LEAK"),
        ("m204-vibration", "eq_m204", "M-204 vibration after restart", 38, 4, "VIBRATION"),
        ("p101-flange", "eq_p101", "P-101 discharge flange leak repaired", 17, 5, "LEAK"),
        ("ahu12-airflow", "eq_ahu12", "AHU-12 low airflow investigation", 4, None, "LOW_FLOW"),
    )
    for key, equipment_id, title, days, hours, problem in samples:
        identifier = f"wo_demo_rel_{key}"
        if equipment_id not in context.equipment_ids or db.get(WorkOrder, identifier):
            continue
        equipment = db.get(Equipment, equipment_id)
        equipment.created_at = min(equipment.created_at, earliest.replace(tzinfo=None).isoformat())
        failed = now - timedelta(days=days)
        restored = (failed + timedelta(hours=hours)).isoformat() if hours else None
        order = create_work_order(
            db, {"id": identifier, "title": title, "equipment_id": equipment_id,
                 "status": "done" if hours else "open", "work_type": "corrective"},
            actor=context.actor, user_id=context.user_id, source="demo", fire_webhooks=False, commit=False,
        )
        order.created_at = failed.isoformat()
        order.completed_at = restored
        category = (failures.equipment_category(db, order) or "").strip()
        wanted = {"problem": problem, "cause": "WEAR", "remedy": "REPAIRED"} if hours else {"problem": problem}
        codes = {row["dimension_key"]: row["id"] for row in service.list_codes(db, category=category)
                 if row["dimension_key"] in active and row["selectable"]
                 and (category or not row["equipment_category"]) and row["code"] == wanted.get(row["dimension_key"])}
        failures.save(db, order, {"is_failure": True, "failed_at": failed.isoformat(), "restored_at": restored,
                                  "codes": codes, "note": None}, context.actor, context.user_id, quiet=True)
