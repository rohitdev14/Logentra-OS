"""Reserved catalog rows for the fictional Northbrook Works demo."""

from logentra_server.auth import Principal
from logentra_server.models import Area, Equipment, Site, WorkOrder

from . import catalog, ledger, whereused
from .models import Movement, StockLevel, Part, Storeroom, Unit

PARTS = (
    ("BRG-6205", "Ball bearing 6205-2RS", "Bearings", "ea"),
    ("SEAL-P101", "Mechanical seal kit for P-101", "Pumps", "set"),
    ("BELT-B58", "V-belt B58", "Drives", "ea"),
    ("FLT-OIL-01", "Spin-on oil filter", "Filters", "ea"),
    ("CPL-INS-M204", "Coupling insert for M-204", "Drives", "ea"),
    ("FLT-PNL-592", "Pleated filter panel", "Filters", "ea"),
    ("FUSE-10A", "Cartridge fuse 10 A", "Electrical", "ea"),
    ("FUSE-16A", "Cartridge fuse 16 A", "Electrical", "ea"),
    ("BOLT-M8X40", "Hex bolt M8 × 40", "Fasteners", "box"),
    ("NUT-M8", "Hex nut M8", "Fasteners", "box"),
    ("GSK-SHEET-3", "Gasket sheet 3 mm", "Seals", "m"),
    ("OIL-HYD-46", "Hydraulic oil ISO 46", "Lubricants", "l"),
    ("GREASE-CART", "Grease cartridge", "Lubricants", "ea"),
    ("TIE-200", "Cable ties 200 mm", "Electrical", "box"),
)


def seed_demo(context):
    db = context.db
    principal = Principal(mode="open", username=context.actor, user_id=context.user_id)
    site = db.get(Site, "site_northbrook")
    area = db.get(Area, "area_nbk_1")
    rooms = (
        ("sto_demo_main", "MAIN", "Main storeroom", None),
        (
            "sto_demo_crib",
            "PUMP-CRIB",
            "Pump House crib",
            area.id if area and site and area.site_id == site.id else None,
        ),
    )
    for identifier, code, name, area_id in rooms:
        existing = db.get(Storeroom, identifier)
        collision = db.query(Storeroom.id).filter_by(code=catalog.normalise_key(code)).first()
        if collision and collision.id != identifier:
            continue
        values = {
            "name": name,
            "site_id": site.id if site else None,
            "area_id": area_id,
            "active": True,
            "note": None,
        }
        if existing is None:
            values["code"] = code
        catalog.save_storeroom(
            db, values, principal, existing.id if existing else None, reserved_id=identifier
        )

    consumption = {
        3: ("AHU-12 belt replacement close-out, photos filed", "done", 1000),
        4: ("P-101 oil filter change, 4,000 h service", "closed", 1000),
        12: ("P-101 oil filter change, 4,000 h service", "closed", 2000),
    }
    for index, (number, name, category, code) in enumerate(PARTS, start=1):
        identifier = f"part_demo_{index:02}"
        existing = db.get(Part, identifier)
        collision = db.query(Part.id).filter_by(part_key=catalog.normalise_key(number)).first()
        unit = db.get(Unit, code)
        if (collision and collision.id != identifier) or not unit or not unit.active:
            continue
        catalog.save_part(
            db,
            {
                "part_number": number,
                "name": name,
                "category": category,
                "unit_code": code,
                "active": True,
                "description": None,
                "manufacturer": None,
                "manufacturer_part_number": None,
            },
            principal,
            existing.id if existing else None,
            reserved_id=identifier,
        )
        room_id = rooms[index % 2][0]
        room = db.get(Storeroom, room_id)
        if not room or not room.active:
            continue
        # Never replace a baseline once a user has built history on it.
        pair = dict(part_id=identifier, storeroom_id=room_id)
        history = db.query(Movement).filter_by(**pair)
        level = db.get(StockLevel, (identifier, room_id))
        if not level and history.first():
            continue
        if level:
            opening = history.filter_by(demo_opening=True, reason="opening").first()
            if not opening or history.filter_by(demo_opening=False).first():
                continue
            history.filter_by(kind="issue", demo_opening=True).delete()
            if history.count() != 1:
                continue
            limits = (level.min_milli, level.reorder_milli)
            history.filter_by(id=opening.id).delete()
            db.delete(level)
            db.flush()
        else:
            limits = (3000, 6000) if index <= 5 else (None, None)
        amount = {2: 1000, 3: 2000, 11: 12500, 12: 40000}.get(index, 8000)
        ledger.post(
            db,
            kind="adjustment",
            part=db.get(Part, identifier),
            storeroom=room,
            quantity_milli=amount,
            principal=principal,
            reason="opening",
            demo_opening=True,
        )
        level = db.get(StockLevel, (identifier, room_id))
        level.min_milli, level.reorder_milli = limits
        db.flush()

        if index in consumption:
            title, status, amount = consumption[index]
            order = db.query(WorkOrder).filter_by(title=title, status=status).order_by(WorkOrder.id).first()
            if order:
                ledger.post(
                    db,
                    kind="issue",
                    part=db.get(Part, identifier),
                    storeroom=room,
                    quantity_milli=-amount,
                    principal=principal,
                    work_order_id=order.id,
                    reference=order.id,
                    demo_opening=True,
                )


    for equipment_id, part_id, note in (
        ("eq_p101", "part_demo_02", "Pump House seal kit"),
        ("eq_m204", "part_demo_05", "Coupling insert for the drive"),
        ("eq_ahu12", "part_demo_03", "Supply fan drive belt"),
        ("eq_tk03", "part_demo_11", "Gasket sheet for the access cover"),
    ):
        if db.get(Equipment, equipment_id) and db.get(Part, part_id):
            whereused.put(db, principal, equipment_id, part_id, note, preserve=True)
