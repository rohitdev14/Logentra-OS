"""Bundled failure-code library."""

from pathlib import Path

from logentra_server.modules import ModuleManifest, NavSlot
from logentra_server.route_policies import authenticated

from .models import RelBase
from .router import build_router
from .starter import seed_demo

ROOT = Path(__file__).resolve().parent
PREFIX = "/api/reliability"
READ, RECORD, MANAGE = "reliability.read", "reliability.record", "reliability.manage"

MANIFEST = ModuleManifest(
    name="reliability",
    title="Reliability",
    permissions=(READ, RECORD, MANAGE),
    # Record permission is reserved for the later work-order workflow.
    role_grants={"supervisor": (READ, RECORD), "technician": (READ, RECORD)},
    router_factory=build_router,
    route_policies={
        ("GET", PREFIX + "/dimensions"): authenticated(READ),
        ("PATCH", PREFIX + "/dimensions/{key}"): authenticated(MANAGE, scoped=False),
        ("GET", PREFIX + "/codes"): authenticated(READ),
        ("POST", PREFIX + "/codes"): authenticated(MANAGE, scoped=False),
        ("PATCH", PREFIX + "/codes/{id}"): authenticated(MANAGE, scoped=False),
        ("DELETE", PREFIX + "/codes/{id}"): authenticated(MANAGE, scoped=False),
        ("POST", PREFIX + "/codes/starter"): authenticated(MANAGE, scoped=False),
    },
    metadata=RelBase.metadata,
    versions_path=ROOT / "versions",
    seed_demo=seed_demo,
    guide_pages=(ROOT.parents[2] / "docs/guide/13-failure-codes-and-reliability.md",),
    nav=(NavSlot("admin", "reliability.codes", "Failure codes", MANAGE),),
    assets_path=ROOT / "assets",
    script="reliability.js",
)
