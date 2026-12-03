"""Plan changes, scheduled work generation, and close handling."""

import logging
from datetime import UTC, date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.orm import joinedload

from logentra_server import authz, sitetime, workorders
from logentra_server.models import Equipment, Template, User, WorkOrder
from logentra_server.utils import uid

from . import schedule
from .models import Occurrence, Plan

PENDING = ("scheduled", "open")
# Alembic configures the root logger during startup migrations.
log = logging.getLogger()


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
    if plan.active and plan.equipment_id and occurrence_at(db, plan, plan.next_due_at) is None:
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
        "overdue": bool(pending_due and schedule.in_zone(pending_due, zone).date() < today),
    }


def open_order_exists(db, plan_id):
    return db.scalar(select(Occurrence.id).join(WorkOrder).where(
        Occurrence.plan_id == plan_id, WorkOrder.status.in_((*workorders.OPENISH, "done")),
    ).limit(1)) is not None


def missing_order(occurrence):
    return occurrence.status in PENDING and occurrence.work_order_id is None


def open_work_order(db, plan, occurrence):
    if not missing_order(occurrence):
        return 0
    template = db.get(Template, plan.template_id) if plan.template_id else None
    assignee = db.get(User, plan.assignee_id) if plan.assignee_id else None
    notes = [plan.instructions, f"PM plan {plan.id}"]
    if template:
        notes.append(f"Template: {template.name}")
    order = workorders.create_work_order(db, {
        "title": f"{plan.equipment.tag} · {plan.title}", "description": "\n".join(filter(None, notes)),
        "equipment_id": plan.equipment_id, "priority": plan.priority, "due_at": occurrence.due_at,
        "assignee_id": assignee.id if assignee and eligible_assignee(assignee, plan.equipment) else None,
    }, actor="system", source="pm", commit=False)
    occurrence.work_order_id = order.id
    occurrence.status = "open"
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
            select(Plan, has_orphan).where(Plan.active == 1, Plan.equipment_id.is_not(None))
            .options(joinedload(Plan.equipment)).order_by(Plan.id)
        )
        eligible = []
        for plan, orphan in candidates:
            try:
                zone = sitetime.zone_for_equipment(db, plan.equipment)
                if orphan or schedule.lead_reached(plan.next_due_at, plan.lead_days, now, zone):
                    eligible.append(plan.id)
            except Exception:
                log.exception("Could not check PM plan %s", plan.id)
    count = 0
    for plan_id in eligible:
        try:
            with session_factory.begin() as db:
                created = generate_plan(db, plan_id, now)
        except Exception:
            log.exception("PM generation failed for plan %s", plan_id)
        else:
            count += created
    return count


def on_work_order_closed(db, event):
    order = db.get(WorkOrder, event.work_order_id)
    if order is None or order.source != "pm":
        return
    occurrence = db.scalar(select(Occurrence).where(Occurrence.work_order_id == order.id))
    if occurrence is None:
        return
    plan = lock_plan(db, occurrence.plan_id)
    occurrence.status = "done"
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
