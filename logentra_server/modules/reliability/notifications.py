"""Repeat-failure crossings and the weekly snapshot in the daily digest."""

from datetime import datetime, timedelta, timezone
from math import inf, nextafter
from types import SimpleNamespace

from logentra_server import sitetime
from logentra_server.auth import principal_from_user
from logentra_server.models import Equipment, WorkOrder
from logentra_server.notifications import DigestSection, Draft, NotificationType
from logentra_server.notifications.presets import NotificationPreset, PresetRule
from logentra_server.notifications.types import label

from . import failures, metrics, reports
from .events import FailureRecorded
from .models import Failure

TYPE = "reliability.repeat_failure"
PERMISSION = "reliability.read"


def repeat_failure(db, event):
    trigger = db.get(WorkOrder, event.work_order_id)
    if trigger is None or not trigger.equipment_id or trigger.equipment_id != event.equipment_id:
        return None
    # Serialize recounts for simultaneous saves on the same equipment.
    equipment = db.query(Equipment).filter_by(id=trigger.equipment_id).with_for_update(key_share=True).one_or_none()
    saved = db.get(Failure, trigger.id)
    if equipment is None or saved is None:
        return None
    instant = failures.as_metric_record(trigger, saved).failed_at
    config = failures.settings(db)
    threshold, days = config["repeat_failure_count"], config["repeat_failure_days"]
    # The engine uses [start, end). Advance endpoints to express (start, end].
    window = metrics.Window(nextafter(instant - days * 86400, inf), nextafter(instant, inf))
    counted = []
    candidates = (db.query(WorkOrder, Failure).join(Failure, Failure.work_order_id == WorkOrder.id)
                  .filter(WorkOrder.equipment_id == equipment.id, WorkOrder.work_type == "corrective",
                          Failure.is_failure == 1, Failure.kind == "failure"))
    for order, row in candidates:
        accepted, _ = metrics.classify([failures.as_metric_record(order, row)], window)
        if accepted:
            counted.append((accepted[0].failed_at, order.id))
    counted.sort()
    if len(counted) < threshold or counted[threshold - 1][1] != trigger.id:
        return None
    zone = sitetime.zone_for_equipment(db, equipment)
    date = datetime.fromtimestamp(instant, zone).date().isoformat()
    return Draft(
        "Repeat failures", (f"Equipment: {label(equipment.tag)}",
                            f"Failures: {len(counted)} in {days} days", f"Latest failure: {date}"),
        f"{TYPE}:{equipment.id}:{trigger.id}", "/?view=reliability.summary", "warning",
        equipment.site_id, equipment.area_id,
    )


def week(db, recipient, epoch):
    if recipient.user is not None:
        principal = principal_from_user(recipient.user)
        if not principal.can(PERMISSION):
            return []
    else:
        principal = SimpleNamespace(site_id=recipient.site_id, area_id=recipient.area_id,
                                    scoped=bool(recipient.site_id or recipient.area_id))
    zone = sitetime.zone_for_site(db, recipient.site_id)
    clock = datetime.fromtimestamp(epoch, timezone.utc)
    today = clock.astimezone(zone).date()
    monday = today - timedelta(days=today.weekday())
    bounds = metrics.Window(reports._boundary(monday, zone), epoch)
    data = reports.load(db, principal, monday.isoformat(), today.isoformat(), clock=clock, bounds=bounds)
    figures = data.measures("equipment")["total"]
    count = figures["failures"]
    return [f"Failures this week: {count}, downtime {figures['downtime_hours']:g} h"] if count else []


NOTIFICATION_TYPES = (
    NotificationType(TYPE, "Repeat failures", "reliability", (FailureRecorded,), PERMISSION, repeat_failure,
                     throttle_seconds=10 * 365 * 86400),
)
SECTIONS = (DigestSection("reliability.week", "Reliability this week", PERMISSION, week),)
PRESETS = (
    NotificationPreset("reliability_repeat_failures", "Repeat failures to supervisors",
                       "Send repeat-failure notices to supervisors in the in-app inbox.", "reliability", (),
                       (PresetRule(TYPE, "role", "supervisor", "inbox"),)),
)
