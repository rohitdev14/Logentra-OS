"""Calendar PM snapshots in the same site-local terms as the plan badges."""

from datetime import datetime, timedelta, timezone

from logentra_server import sitetime
from logentra_server.notifications import DigestSection

from . import schedule, service
from .models import Plan
from .router import pending_due_query


def _calendar(db, recipient):
    pending = pending_due_query(db)
    return (service.scoped_plans(db, recipient).filter(Plan.trigger == "calendar")
            .outerjoin(pending, Plan.id == pending.c.plan_id).add_columns(pending.c.due_at))


def _due_this_week(db, recipient, epoch):
    now = datetime.fromtimestamp(epoch, timezone.utc)
    count = 0
    for plan, pending in _calendar(db, recipient):
        if not plan.active or not plan.equipment_id:
            continue
        zone = sitetime.zone_for_equipment(db, plan.equipment)
        today = now.astimezone(zone).date()
        due = schedule.in_zone(pending or plan.next_due_at, zone).date()
        count += today <= due <= today + timedelta(days=6 - today.weekday())
    return [f"Calendar plans due: {count}"] if count else []


def _overdue(db, recipient, epoch):
    now = datetime.fromtimestamp(epoch, timezone.utc)
    count = sum(bool(pending and schedule.date_passed(pending, now, sitetime.zone_for_equipment(db, plan.equipment)))
                for plan, pending in _calendar(db, recipient))
    return [f"Calendar plans overdue: {count}"] if count else []


SECTIONS = (
    DigestSection("pm.due_this_week", "PM due this week", "pm.read", _due_this_week),
    DigestSection("pm.overdue", "PM overdue", "pm.read", _overdue),
)
