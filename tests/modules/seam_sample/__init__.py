"""Fixture for exercising the module manifest in integration tests."""
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy import Column, MetaData, Table, Text, select

from logentra_server.domain_events import ReadingsRecorded
from logentra_server.modules import ModuleManifest, NavSlot
from logentra_server.route_policies import authenticated

ROOT = Path(__file__).resolve().parent
PERMISSION = "seam_sample.read"
metadata = MetaData()
samples = Table(
    "seam_sample_entries", metadata,
    Column("kind", Text, primary_key=True),
    Column("subject", Text, primary_key=True),
)


def build_router(get_db, get_principal, settings, storage):
    router = APIRouter()

    @router.get("/entries")
    def list_entries(db=Depends(get_db)):
        rows = db.execute(select(samples).order_by(samples.c.kind, samples.c.subject))
        return {"entries": [dict(row) for row in rows.mappings()]}

    return router


def record_readings(db, event):
    if event.reading_ids:
        db.execute(samples.insert(), [{"kind": "reading", "subject": identifier} for identifier in event.reading_ids])


def subscribe(bus):
    bus.subscribe(ReadingsRecorded, record_readings, name="seam_sample.readings")


class SampleJob:
    def __init__(self, session_factory, settings):
        self.sessions = session_factory

    def start(self):
        with self.sessions.begin() as db:
            db.execute(samples.delete().where(samples.c.kind == "job"))
            db.execute(samples.insert().values(kind="job", subject="started"))

    def stop(self):
        with self.sessions.begin() as db:
            db.execute(samples.insert().values(kind="job", subject="stopped"))


def seed_demo(context):
    assert "eq_p101" in context.equipment_ids
    context.db.execute(samples.delete().where(samples.c.kind == "demo"))
    context.db.execute(samples.insert().values(kind="demo", subject="P-101 at Northbrook Works"))


MANIFEST = ModuleManifest(
    name="seam_sample",
    title="Inspection sample",
    permissions=(PERMISSION,),
    role_grants={"admin": (PERMISSION,)},
    router_factory=build_router,
    route_policies={("GET", "/api/seam_sample/entries"): authenticated(PERMISSION, scoped=False)},
    register_subscribers=subscribe,
    jobs={"sample": SampleJob},
    metadata=metadata,
    versions_path=ROOT / "versions",
    seed_demo=seed_demo,
    guide_pages=(ROOT / "seam-sample.md",),
    nav=(NavSlot("operations", "seam_sample.entries", "Inspection sample", PERMISSION),),
    assets_path=ROOT / "assets",
    script="entries.js",
)
