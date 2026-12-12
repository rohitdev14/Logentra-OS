"""Plan changes, scheduled work generation, and close handling."""

from collections import defaultdict
import logging
from math import isfinite
from datetime import UTC, date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import delete, or_, select, tuple_, update
from sqlalchemy.orm import joinedload

from logentra_server import authz, sitetime, workorders
from logentra_server.bus import get_bus
from logentra_server.models import Equipment, Reading, Template, User, WorkOrder
from logentra_server.utils import uid

from . import meter, schedule
from .events import PMDue, PMOverdue
from .models import Occurrence, Plan

PENDING = ("scheduled", "open")


def clock():
    return datetime.now(UTC)


def lock_plan(db, plan_id):
    # Lock before reading the schedule on both PostgreSQL and SQLite.
    db.execute(update(Plan).where(Plan.id == plan_id).values(updated_at=Plan.updated_at))
    return db.get(Plan, plan_id, populate_existing=True)


def scoped_plans(db, principal):
    query = db.query(Plan).outerjoin(Equipment, Plan.equipment_id == Equipment.id)
    return authz.scope_query(query, Equipment, principal).options(joinedload(Plan.equipment))


def visible_plan(db, principal, plan_id):
    plan = scoped_plans(db, principal).filter(Plan.id == plan_id).one_or_none()
    if plan is None:
        raise HTTPException(404, "PM plan not found")
    return plan


def eligible_assignee(user, equipment):
    return user.is_active and (not user.site_id or user.site_id == equipment.site_id) and (
        not user.area_id or user.area_id == equipment.area_id
    )


def occurrence_at(db, plan, due_at):
    return db.scalar(select(Occurrence).where(Occurrence.plan_id == plan.id, Occurrence.due_at == due_at))


def schedule_next(db, plan):
    if (plan.trigger == "calendar" and plan.active and plan.equipment_id
            and occurrence_at(db, plan, plan.next_due_at) is None):
        db.add(Occurrence(id=uid("pmo"), plan_id=plan.id, due_at=plan.next_due_at, status="scheduled"))


def save_plan(db, plan, values, equipment, principal, now):
    values = values.copy()
    zone = sitetime.zone_for_equipment(db, equipment)
    if "next_due_at" in values:
        try:
            values["next_due_at"], values["anchor_local"] = schedule.parse_due(values["next_due_at"], zone)
        except (ValueError, OverflowError):
            raise HTTPException(422, "Enter a valid next due date") from None
    if values.get("template_id") and db.get(Template, values["template_id"]) is None:
        raise HTTPException(404, "Template not found")
    if values.get("assignee_id"):
        assignee = authz.require_object(db, principal, "user", values["assignee_id"], "assign")
        if not eligible_assignee(assignee, equipment):
            raise HTTPException(404, "Assignee not found for this equipment")
    parameter = values.get("meter_parameter", plan.meter_parameter)
    if parameter is not None and equipment is not None and (
        "meter_parameter" in values or "meter_rollover" in values
    ):
        pair = (equipment.id, parameter)
        if pair not in meter.parameters(db, {pair}):
            raise HTTPException(404, "Meter parameter not found on this equipment")
        if parameter != plan.meter_parameter or values.get("meter_rollover", plan.meter_rollover) != plan.meter_rollover:
            latest = meter.latest_readings(db, {pair}).get(pair)
            values["meter_last"] = latest.value if latest is not None else None
    due_changed = values.get("next_due_at", plan.next_due_at) != plan.next_due_at
    if plan.id is not None and (due_changed or values.get("active") is False):
        db.execute(delete(Occurrence).where(Occurrence.plan_id == plan.id, Occurrence.status == "scheduled"))
    for key, value in values.items():
        setattr(plan, key, value)
    plan.updated_at = schedule.utc_text(now)
    db.add(plan)
    db.flush()
    schedule_next(db, plan)


def flags(db, plan, pending_due, now):
    zone = sitetime.zone_for_equipment(db, plan.equipment)
    today = now.astimezone(zone).date()
    limit = date.fromordinal(min(today.toordinal() + plan.lead_days, date.max.toordinal()))
    return {
        "due": bool(plan.active and plan.equipment_id and schedule.in_zone(plan.next_due_at, zone).date() <= limit),
        "overdue": bool(pending_due and schedule.date_passed(pending_due, now, zone)),
    }


def open_order_exists(db, plan_id):
    return db.scalar(select(Occurrence.id).join(WorkOrder).where(
        Occurrence.plan_id == plan_id, WorkOrder.status.in_((*workorders.OPENISH, "done")),
    ).limit(1)) is not None


def missing_order(occurrence):
    return occurrence.status in PENDING and occurrence.work_order_id is None


def open_work_order(db, plan, occurrence, *, fire_webhooks=True):
    if not missing_order(occurrence):
        return 0
    template = db.get(Template, plan.template_id) if plan.template_id else None
    assignee = db.get(User, plan.assignee_id) if plan.assignee_id else None
    notes = [plan.instructions, f"PM plan {plan.id}"]
    if template:
        notes.append(f"Template: {template.name}")
    values = {
        "title": f"{plan.equipment.tag} · {plan.title}", "description": "\n".join(filter(None, notes)),
        "equipment_id": plan.equipment_id, "priority": plan.priority, "due_at": occurrence.due_at,
        "work_type": "preventive",
        "assignee_id": assignee.id if assignee and eligible_assignee(assignee, plan.equipment) else None,
    }
    if occurrence.due_meter is not None:
        reading = db.get(Reading, occurrence.reading_id) if occurrence.reading_id else None
        values.update(parameter_key=reading.parameter_key if reading else plan.meter_parameter,
                      linked_reading_id=occurrence.reading_id)
    order = workorders.create_work_order(db, values, actor="system", source="pm", commit=False,
                                         fire_webhooks=fire_webhooks)
    first_open = occurrence.status == "scheduled"
    occurrence.work_order_id = order.id
    occurrence.status = "open"
    if first_open:
        get_bus().publish(db, PMDue(plan.id, occurrence.id, order.id, plan.equipment_id,
                                    occurrence.due_at, plan.trigger, actor="system", quiet=not fire_webhooks))
    return 1


def orphaned_occurrences():
    return select(Occurrence).where(Occurrence.status == "open", Occurrence.work_order_id.is_(None))


def generate_fixed(db, plan, now, zone):
    # Restore previously opened slots even if the fixed cursor has already advanced.
    created = 0
    for occurrence in db.scalars(orphaned_occurrences().where(
        Occurrence.plan_id == plan.id, Occurrence.due_at < plan.next_due_at,
    ).order_by(Occurrence.due_at)):
        created += open_work_order(db, plan, occurrence)

    while schedule.lead_reached(plan.next_due_at, plan.lead_days, now, zone):
        try:
            following = schedule.next_fixed(plan, zone)
        except (ValueError, OverflowError):
            # Leave the last generated occurrence intact at the end of the supported calendar.
            plan.active = 0
            following = None
        earlier_slot = following is not None and schedule.lead_reached(following, plan.lead_days, now, zone)
        occurrence = occurrence_at(db, plan, plan.next_due_at)
        if occurrence is None:
            occurrence = Occurrence(id=uid("pmo"), plan_id=plan.id, due_at=plan.next_due_at, status="scheduled")
            db.add(occurrence)
        if earlier_slot:
            if missing_order(occurrence):
                occurrence.status = "skipped"
        else:
            created += open_work_order(db, plan, occurrence)
        if following is None:
            break
        plan.next_due_at = following
        plan.updated_at = schedule.utc_text(now)
    return created


def generate_plan(db, plan_id, now):
    plan = lock_plan(db, plan_id)
    if not plan or not plan.active or not plan.equipment:
        return 0
    if plan.trigger == "meter":
        return restore_meter_order(db, plan)
    zone = sitetime.zone_for_equipment(db, plan.equipment)
    if plan.recurrence == "floating":
        if open_order_exists(db, plan.id):
            return 0
        orphan = db.scalar(orphaned_occurrences().where(
            Occurrence.plan_id == plan.id,
        ).order_by(Occurrence.due_at).limit(1))
        if orphan is not None:
            return open_work_order(db, plan, orphan)
        if not schedule.lead_reached(plan.next_due_at, plan.lead_days, now, zone):
            return 0
        occurrence = occurrence_at(db, plan, plan.next_due_at)
        if occurrence is None:
            occurrence = Occurrence(id=uid("pmo"), plan_id=plan.id, due_at=plan.next_due_at, status="scheduled")
            db.add(occurrence)
        return open_work_order(db, plan, occurrence)
    created = generate_fixed(db, plan, now, zone)
    schedule_next(db, plan)
    return created


def generate(session_factory, *, now=None):
    """Open eligible work, serializing each plan in its own transaction."""
    now = clock() if now is None else now
    with session_factory() as db:
        has_orphan = orphaned_occurrences().where(Occurrence.plan_id == Plan.id).exists()
        candidates = db.execute(
            select(Plan, has_orphan).where(
                Plan.active == 1, Plan.equipment_id.is_not(None), or_(Plan.trigger == "calendar", has_orphan),
            )
            .options(joinedload(Plan.equipment)).order_by(Plan.id)
        )
        eligible = []
        for plan, orphan in candidates:
            try:
                if orphan or (plan.trigger == "calendar" and schedule.lead_reached(
                    plan.next_due_at, plan.lead_days, now, sitetime.zone_for_equipment(db, plan.equipment),
                )):
                    eligible.append(plan.id)
            except Exception:
                logging.getLogger(__name__).exception("Could not check PM plan %s", plan.id)
    count = 0
    for plan_id in eligible:
        try:
            with session_factory.begin() as db:
                created = generate_plan(db, plan_id, now)
        except Exception:
            logging.getLogger(__name__).exception("PM generation failed for plan %s", plan_id)
        else:
            count += created
    return count


def notify_overdue(session_factory, now=None):
    """Claim the first local-date overdue notice for each open calendar occurrence."""
    now = clock() if now is None else now
    with session_factory() as db:
        if getattr(db.info.get("notification_settings"), "demo_mode", False):
            return 0
        candidates = db.execute(
            select(Occurrence.id, Occurrence.plan_id, Occurrence.work_order_id, Occurrence.due_at, Equipment)
            .join(Plan, Occurrence.plan_id == Plan.id).join(Equipment, Plan.equipment_id == Equipment.id)
            .join(WorkOrder, Occurrence.work_order_id == WorkOrder.id)
            .where(Occurrence.status == "open", Occurrence.overdue_notified_at.is_(None),
                   Plan.trigger == "calendar", WorkOrder.status.in_(workorders.OPENISH))
        )
        due = [(oid, pid, wid, due_at, equipment.id) for oid, pid, wid, due_at, equipment in candidates
               if schedule.date_passed(due_at, now, sitetime.zone_for_equipment(db, equipment))]

    count = 0
    for oid, pid, wid, due_at, eid in due:
        with session_factory.begin() as db:
            # The claim is the first statement in this transaction, including on SQLite.
            claimed = db.execute(
                update(Occurrence)
                .where(Occurrence.id == oid, Occurrence.status == "open", Occurrence.overdue_notified_at.is_(None),
                       Occurrence.work_order_id == wid, Occurrence.due_at == due_at,
                       select(Plan.id).where(Plan.id == pid, Plan.trigger == "calendar", Plan.equipment_id == eid).exists(),
                       select(WorkOrder.id).where(WorkOrder.id == wid, WorkOrder.status.in_(workorders.OPENISH)).exists())
                .values(overdue_notified_at=schedule.utc_text(now))
            )
            if claimed.rowcount:
                get_bus().publish(db, PMOverdue(pid, oid, wid, eid, due_at, actor="system"))
                count += 1
    return count


def meter_order_exists(db, plan_id):
    return open_order_exists(db, plan_id) or db.scalar(select(Occurrence.id).where(
        Occurrence.plan_id == plan_id, Occurrence.status == "open", Occurrence.work_order_id.is_not(None),
    ).limit(1)) is not None


def restore_meter_order(db, plan, *, fire_webhooks=True):
    orphan = db.scalar(orphaned_occurrences().where(
        Occurrence.plan_id == plan.id, Occurrence.due_meter.is_not(None),
    ).order_by(Occurrence.due_at).limit(1))
    if orphan is not None and not meter_order_exists(db, plan.id):
        return open_work_order(db, plan, orphan, fire_webhooks=fire_webhooks)
    return 0


def open_meter_slot(db, plan, reading, *, fire_webhooks):
    while plan.meter_last >= plan.meter_next_due - plan.meter_lead:
        existing = db.scalar(select(Occurrence).where(
            Occurrence.plan_id == plan.id, Occurrence.due_meter == plan.meter_next_due,
        ))
        if existing is None:
            due_at = sitetime.utc_iso_z(reading.ts)
            if occurrence_at(db, plan, due_at) is not None:
                # Keep the calendar timestamp unique. A later reading can open this threshold.
                return 0
            occurrence = Occurrence(id=uid("pmo"), plan_id=plan.id, due_at=due_at, due_meter=plan.meter_next_due,
                                    reading_id=reading.id, status="scheduled")
            db.add(occurrence)
            return open_work_order(db, plan, occurrence, fire_webhooks=fire_webhooks)
        if existing.status in PENDING:
            return open_work_order(db, plan, existing, fire_webhooks=fire_webhooks)
        # A reset or manual threshold edit can revisit an already completed cycle.
        following = plan.meter_next_due + plan.meter_interval
        if not isfinite(following) or following <= plan.meter_next_due:
            return 0
        plan.meter_next_due = following
    return 0


def on_readings_recorded(db, event):
    if not event.reading_ids:
        return
    grouped = defaultdict(list)
    readings = db.scalars(select(Reading).where(Reading.id.in_(event.reading_ids), Reading.quality != "bad")
                          .order_by(Reading.ts, Reading.id))
    for reading in readings:
        if isfinite(reading.value):
            grouped[reading.equipment_id, reading.parameter_key].append(reading)
    if not grouped:
        return
    # All ingests lock matching plans in the same order, including mixed batches.
    identifiers = db.scalars(select(Plan.id).where(
        Plan.active == 1, Plan.trigger == "meter", tuple_(Plan.equipment_id, Plan.meter_parameter).in_(grouped),
    ).order_by(Plan.id)).all()
    for identifier in identifiers:
        plan = lock_plan(db, identifier)
        if not plan or not plan.active or plan.trigger != "meter":
            continue
        samples = grouped.get((plan.equipment_id, plan.meter_parameter))
        if not samples or not plan.equipment:
            continue
        fire_webhooks = not event.quiet
        blocked = meter_order_exists(db, plan.id) or restore_meter_order(db, plan, fire_webhooks=fire_webhooks)
        for reading in samples:
            if meter.observe(plan, reading.value) and not blocked:
                blocked = open_meter_slot(db, plan, reading, fire_webhooks=fire_webhooks)


def rebaseline_meter(db, plan, at):
    pair = (plan.equipment_id, plan.meter_parameter)
    latest = meter.latest_readings(db, {pair}).get(pair)
    value = meter.value_and_reset(plan, latest.value)[0] if latest is not None else 0
    following = value + plan.meter_interval
    if not isfinite(following) or following <= value:
        plan.active = 0
    else:
        plan.meter_next_due = following
        plan.meter_last = value
    plan.updated_at = at
    db.execute(delete(Occurrence).where(Occurrence.plan_id == plan.id, Occurrence.status == "scheduled"))


def on_work_order_closed(db, event):
    order = db.get(WorkOrder, event.work_order_id)
    if order is None or order.source != "pm":
        return
    occurrence = db.scalar(select(Occurrence).where(Occurrence.work_order_id == order.id))
    if occurrence is None:
        return
    plan = lock_plan(db, occurrence.plan_id)
    occurrence.status = "done"
    if plan and plan.active and plan.trigger == "meter":
        rebaseline_meter(db, plan, event.at)
        return
    if plan and plan.active and plan.recurrence == "floating" and plan.equipment:
        zone = sitetime.zone_for_equipment(db, plan.equipment)
        periods = 1
        try:
            while True:
                following = schedule.next_floating(plan, order.closed_at, zone, periods=periods)
                existing = occurrence_at(db, plan, following)
                if existing is None or existing.status not in ("done", "skipped"):
                    break
                periods += 1
        except (ValueError, OverflowError):
            plan.active = 0
            return
        db.execute(delete(Occurrence).where(Occurrence.plan_id == plan.id, Occurrence.status == "scheduled"))
        plan.next_due_at = following
        plan.updated_at = event.at
        schedule_next(db, plan)


def seed_demo(context):
    db = context.db
    equipment = db.get(Equipment, "eq_p101") if "eq_p101" in context.equipment_ids else None
    if equipment is None:
        return
    seed_calendar_demo(db, equipment)
    seed_meter_demo(db, equipment)


def seed_calendar_demo(db, equipment):
    identifier = "pm_demo_pump"
    existing = db.get(Plan, identifier)
    if existing is not None:
        if existing.equipment_id == equipment.id:
            return
        db.delete(existing)
        db.flush()
    now = clock()
    zone = sitetime.zone_for_equipment(db, equipment)
    today = now.astimezone(zone).date()
    next_day = today + timedelta(days=1)
    local_due = next_day.isoformat() if today.month == next_day.month else f"{today.isoformat()}T23:59:59"
    due, anchor = schedule.parse_due(local_due, zone)
    plan = Plan(
        id=identifier, equipment_id=equipment.id, title="Monthly pump inspection",
        instructions="Check the coupling guard and record the pump condition.",
        template_id="tpl_pump" if db.get(Template, "tpl_pump") else None,
        priority="medium", interval_count=1, interval_unit="month", recurrence="fixed",
        lead_days=2, next_due_at=due, anchor_local=anchor, active=1,
        created_at=schedule.utc_text(now), updated_at=schedule.utc_text(now),
    )
    db.add(plan)
    db.flush()
    schedule_next(db, plan)



def seed_meter_demo(db, equipment):
    identifier = "pm_demo_pump_hours"
    existing = db.get(Plan, identifier)
    if existing is not None:
        if existing.equipment_id == equipment.id:
            return
        db.delete(existing)
        db.flush()
    latest = meter.latest_readings(db, {(equipment.id, "run_hours")}).get((equipment.id, "run_hours"))
    if latest is None:
        return
    now = schedule.utc_text(clock())
    db.add(Plan(
        id=identifier, equipment_id=equipment.id, title="Inspect pump by run hours",
        instructions="Check the pump coupling guard.", priority="medium", active=1,
        trigger="meter", meter_parameter="run_hours", meter_interval=250,
        meter_next_due=latest.value + 75, meter_lead=40, meter_last=latest.value,
        template_id="tpl_pump" if db.get(Template, "tpl_pump") else None, created_at=now, updated_at=now,
    ))
