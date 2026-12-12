"""Test-only work-order extension with no routes or persistence of its own."""

from pathlib import Path

from sqlalchemy import func

from logentra_server.models import WorkOrderComment
from logentra_server.modules import ModuleManifest
from logentra_server.work_order_extensions import Requirement, WorkOrderExtension

PERMISSION = "seam_work_order_ext.read"
PANEL = "seam_work_order_ext.comments"
CALLS = []
REQUIRE_COMMENT = True


def applies(order):
    return order.work_type == "corrective" and bool(order.equipment_id)


def comment_counts(db, orders):
    identifiers = tuple(order.id for order in orders)
    CALLS.append(identifiers)
    counts = dict(db.query(WorkOrderComment.work_order_id, func.count())
                  .filter(WorkOrderComment.work_order_id.in_(identifiers))
                  .group_by(WorkOrderComment.work_order_id).all())
    return {identifier: {"comments": counts.get(identifier, 0)} for identifier in identifiers}


def comment_guard(db, order, transition, principal):
    if REQUIRE_COMMENT and transition.to_status == "done" and not db.query(WorkOrderComment.id).filter_by(
        work_order_id=order.id,
    ).first():
        return [Requirement("seam_work_order_ext.comment_required", "Add a comment before completing.", PANEL)]
    return []


def close_guard(db, order, transition, principal):
    if transition.to_status == "closed" and not order.completed_at:
        return [Requirement("seam_work_order_ext.completion_required", "Complete the work order before closing.")]
    return []


MANIFEST = ModuleManifest(
    name="seam_work_order_ext",
    permissions=(PERMISSION,),
    role_grants={"supervisor": (PERMISSION,), "technician": (PERMISSION,)},
    assets_path=Path(__file__).with_name("assets"),
    script="panel.js",
    work_order_extensions=(
        WorkOrderExtension(PANEL, "Comment check", PERMISSION, applies=applies, guard=comment_guard,
                           payload=comment_counts),
        WorkOrderExtension("seam_work_order_ext.audit", "Completion check", PERMISSION,
                           panel=False, guard=close_guard),
    ),
)
