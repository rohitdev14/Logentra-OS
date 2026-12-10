"""The bundled calendar-based preventive-maintenance module."""

from pathlib import Path

from logentra_server.domain_events import ReadingsRecorded, WorkOrderClosed
from logentra_server.modules import ModuleManifest, NavSlot
from logentra_server.route_policies import authenticated

from .digest_sections import SECTIONS
from .events import NOTIFICATION_TYPES
from .job import PMWorker
from .models import PMBase
from .router import build_router
from .service import on_readings_recorded, on_work_order_closed, seed_demo

ROOT = Path(__file__).resolve().parent
PREFIX = "/api/pm_schedules"
READ, WRITE = "pm.read", "pm.write"


def subscribe(bus):
    bus.subscribe(ReadingsRecorded, on_readings_recorded, name="pm_schedules.readings_recorded")
    bus.subscribe(WorkOrderClosed, on_work_order_closed, name="pm_schedules.work_order_closed")


MANIFEST = ModuleManifest(
    name="pm_schedules",
    title="PM schedules",
    permissions=(READ, WRITE),
    role_grants={"supervisor": (READ, WRITE), "technician": (READ,)},
    router_factory=build_router,
    route_policies={
        ("GET", PREFIX + "/plans"): authenticated(READ),
        ("POST", PREFIX + "/plans"): authenticated(WRITE),
        ("GET", PREFIX + "/plans/{plan_id}"): authenticated(READ),
        ("PATCH", PREFIX + "/plans/{plan_id}"): authenticated(WRITE),
        ("DELETE", PREFIX + "/plans/{plan_id}"): authenticated(WRITE),
        ("GET", PREFIX + "/options"): authenticated(WRITE),
        ("GET", PREFIX + "/calendar"): authenticated(READ),
    },
    register_subscribers=subscribe,
    notification_types=NOTIFICATION_TYPES,
    digest_sections=SECTIONS,
    jobs={"generate": PMWorker},
    metadata=PMBase.metadata,
    versions_path=ROOT / "versions",
    seed_demo=seed_demo,
    guide_pages=(ROOT.parents[2] / "docs/guide/11-pm-schedules.md",),
    nav=(NavSlot("operations", "pm_schedules.main", "PM schedules", READ),),
    assets_path=ROOT / "assets",
    script="pm.js",
)
