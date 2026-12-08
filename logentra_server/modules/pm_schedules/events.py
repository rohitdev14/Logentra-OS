"""PM domain events and their notification facts."""

from dataclasses import dataclass

from logentra_server import sitetime
from logentra_server.domain_events import DomainEvent
from logentra_server.models import Equipment, WorkOrder
from logentra_server.notifications import Draft, NotificationType
from logentra_server.notifications.types import _label

from .models import Plan


@dataclass(frozen=True, slots=True)
class PMDue(DomainEvent):
    plan_id: str
    occurrence_id: str
    work_order_id: str
    equipment_id: str
    due_at: str
    trigger: str


@dataclass(frozen=True, slots=True)
class PMOverdue(DomainEvent):
    plan_id: str
    occurrence_id: str
    work_order_id: str
    equipment_id: str
    due_at: str


def _draft(db, event, title, key, *, escalation_role=None):
    plan = db.get(Plan, event.plan_id)
    equipment = db.get(Equipment, event.equipment_id)
    order = db.get(WorkOrder, event.work_order_id)
    if not plan or not equipment or not order:
        return None
    due_date, _ = sitetime.utc_text_to_local(event.due_at, sitetime.zone_for_equipment(db, equipment))
    return Draft(
        title,
        (f"Equipment: {_label(equipment.tag)}", f"Plan: {_label(plan.title)}",
         f"Due date: {due_date}", f"Work order status: {order.status}"),
        f"{key}:{event.occurrence_id}", "/?view=workorders",
        site_id=equipment.site_id, area_id=equipment.area_id, assignee=order.assignee_id,
        escalation_role=escalation_role,
    )


def _due(db, event):
    return _draft(db, event, "PM due", "pm_due")


def _overdue(db, event):
    return _draft(db, event, "PM overdue", "pm_overdue", escalation_role="supervisor")


NOTIFICATION_TYPES = (
    NotificationType("pm.due", "PM due", "pm_schedules", (PMDue,), "pm.read", _due),
    NotificationType("pm.overdue", "PM overdue", "pm_schedules", (PMOverdue,), "pm.read", _overdue),
)
