"""Bundled failure-code library."""

from pathlib import Path

from logentra_server.modules import ModuleManifest, NavSlot
from logentra_server.route_policies import authenticated

from .failures import EXTENSION
from .models import RelBase
from .notifications import NOTIFICATION_TYPES, PRESETS, SECTIONS
from .router import build_router
from .starter import seed_demo

ROOT = Path(__file__).resolve().parent
PREFIX = "/api/reliability"
READ, RECORD, MANAGE = "reliability.read", "reliability.record", "reliability.manage"

MANIFEST = ModuleManifest(
    name="reliability",
    title="Reliability",
    permissions=(READ, RECORD, MANAGE),
    role_grants={"supervisor": (READ, RECORD), "technician": (READ, RECORD)},
    router_factory=build_router,
    route_policies={
        **{("GET", PREFIX + path): authenticated(READ)
           for path in ("/metrics", "/pareto", "/failures", "/failures.csv", "/metrics.csv")},
        ("GET", PREFIX + "/dimensions"): authenticated(READ),
        ("PATCH", PREFIX + "/dimensions/{key}"): authenticated(MANAGE, scoped=False),
        ("GET", PREFIX + "/codes"): authenticated(READ),
        ("POST", PREFIX + "/codes"): authenticated(MANAGE, scoped=False),
        ("PATCH", PREFIX + "/codes/{id}"): authenticated(MANAGE, scoped=False),
        ("DELETE", PREFIX + "/codes/{id}"): authenticated(MANAGE, scoped=False),
        ("POST", PREFIX + "/codes/starter"): authenticated(MANAGE, scoped=False),
        ("GET", PREFIX + "/work-orders/{wid}"): authenticated(READ, "workorders.read"),
        ("PUT", PREFIX + "/work-orders/{wid}"): authenticated(RECORD, any_of=("workorders.create", "workorders.assign")),
        ("GET", PREFIX + "/settings"): authenticated(READ),
        ("PATCH", PREFIX + "/settings"): authenticated(MANAGE, scoped=False),
    },
    notification_types=NOTIFICATION_TYPES,
    digest_sections=SECTIONS,
    notification_presets=PRESETS,
    work_order_extensions=(EXTENSION,),
    metadata=RelBase.metadata,
    versions_path=ROOT / "versions",
    seed_demo=seed_demo,
    guide_pages=(ROOT.parents[2] / "docs/guide/13-failure-codes-and-reliability.md",),
    nav=(NavSlot("admin", "reliability.codes", "Failure codes", MANAGE),
         NavSlot("operations", "reliability.summary", "Reliability", READ)),
    assets_path=ROOT / "assets",
    script="reliability.js",
)
