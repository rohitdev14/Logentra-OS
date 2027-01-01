"""Bundled spare parts catalog."""

from pathlib import Path

from logentra_server.modules import ModuleManifest, NavSlot
from logentra_server.route_policies import authenticated

from .models import SparesBase
from .router import build_router
from .seed import seed_demo
from .workorders import EDIT_PERMISSIONS, EXTENSION

ROOT = Path(__file__).resolve().parent
PREFIX = "/api/spares"
READ, ISSUE, STOCK, MANAGE = "spares.read", "spares.issue", "spares.stock", "spares.manage"

MANIFEST = ModuleManifest(
    name="spares",
    title="Spare parts",
    permissions=(READ, ISSUE, STOCK, MANAGE),
    role_grants={"supervisor": (READ, ISSUE, STOCK), "technician": (READ, ISSUE)},
    router_factory=build_router,
    work_order_extensions=(EXTENSION,),
    route_policies={
        ("GET", PREFIX + "/work-orders/{wid}/parts"): authenticated(READ, "workorders.read"),
        ("POST", PREFIX + "/work-orders/{wid}/parts"): authenticated(ISSUE, any_of=EDIT_PERMISSIONS),
        ("POST", PREFIX + "/work-orders/{wid}/parts/return"): authenticated(ISSUE, any_of=EDIT_PERMISSIONS),
        **{
            ("GET", PREFIX + path): authenticated(READ)
            for path in (
                "/stock",
                "/parts.csv",
                "/stock.csv",
                "/movements.csv",
                "/equipment/{eid}/parts",
                "/parts/{id}/equipment",
                "/movements",
                "/settings",
                "/units",
                "/parts",
                "/parts/{id}",
                "/storerooms",
            )
        },
        ("PUT", PREFIX + "/equipment/{eid}/parts/{part_id}"): authenticated(STOCK),
        ("DELETE", PREFIX + "/equipment/{eid}/parts/{part_id}"): authenticated(STOCK),
        ("PUT", PREFIX + "/stock/levels"): authenticated(STOCK),
        ("POST", PREFIX + "/movements"): authenticated(STOCK),
        ("PATCH", PREFIX + "/settings"): authenticated(MANAGE, scoped=False),
        ("GET", PREFIX + "/integrity"): authenticated(MANAGE, scoped=False),
        ("POST", PREFIX + "/integrity/rebuild"): authenticated(MANAGE, scoped=False),
        ("POST", PREFIX + "/parts"): authenticated(STOCK, scoped=False),
        ("PATCH", PREFIX + "/parts/{id}"): authenticated(STOCK, scoped=False),
        ("DELETE", PREFIX + "/parts/{id}"): authenticated(MANAGE, scoped=False),
        ("POST", PREFIX + "/units"): authenticated(MANAGE, scoped=False),
        ("PATCH", PREFIX + "/units/{code}"): authenticated(MANAGE, scoped=False),
        ("POST", PREFIX + "/storerooms"): authenticated(MANAGE),
        ("PATCH", PREFIX + "/storerooms/{id}"): authenticated(MANAGE),
    },
    metadata=SparesBase.metadata,
    versions_path=ROOT / "versions",
    seed_demo=seed_demo,
    guide_pages=(ROOT.parents[2] / "docs/guide/14-spare-parts.md",),
    nav=(
        NavSlot("operations", "spares.parts", "Spare parts", READ),
        NavSlot("admin", "spares.setup", "Spare parts setup", MANAGE),
    ),
    assets_path=ROOT / "assets",
    script="spares.js",
)
