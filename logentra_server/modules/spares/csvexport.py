"""Stream scoped inventory exports using the same filters as the JSON lists."""

import csv
from datetime import datetime
from decimal import Decimal
from io import StringIO
from zoneinfo import ZoneInfo

from sqlalchemy import func
from starlette.responses import StreamingResponse

from logentra_server import sitetime
from logentra_server.export_safety import safe_cell
from logentra_server.models import Area, Site

from . import catalog, ledger
from .models import Part, StockLevel, Storeroom

MOVEMENT_LIMIT = 100_000
PART_COLUMNS = (
    "part_number",
    "name",
    "description",
    "category",
    "unit",
    "manufacturer",
    "manufacturer_part_number",
    "active",
    "on_hand_total",
    "storerooms_below_minimum",
)
STOCK_COLUMNS = (
    "part_number",
    "name",
    "storeroom_code",
    "storeroom",
    "site",
    "area",
    "unit",
    "on_hand",
    "minimum",
    "reorder_quantity",
    "below_minimum",
)
MOVEMENT_COLUMNS = (
    "id",
    "created_at_utc",
    "created_at_local",
    "part_number",
    "storeroom_code",
    "kind",
    "quantity",
    "balance_after",
    "unit",
    "reason",
    "reference",
    "work_order_id",
    "actor",
)


def _response(filename, columns, rows, *, truncated=False):
    def stream():
        buffer = StringIO()
        writer = csv.writer(buffer)

        def encode(row):
            buffer.seek(0)
            buffer.truncate()
            writer.writerow(safe_cell(cell) for cell in row)
            return buffer.getvalue()

        yield encode(columns)
        for row in rows:
            yield encode(row)

    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if truncated:
        headers["X-Logentra-Truncated"] = "true"
    return StreamingResponse(
        stream(), media_type="text/csv; charset=utf-8", headers=headers
    )


def _quantity(value, decimals):
    return None if value is None else format(Decimal(value).scaleb(-3), f".{decimals}f")


def _boolean(value):
    return "true" if value else "false"


def parts(db, **filters):
    query, scoped_stock = catalog.parts_query(db, **filters)
    totals = (
        scoped_stock.with_entities(
            StockLevel.part_id,
            func.sum(StockLevel.on_hand_milli).label("amount"),
            func.count().filter(ledger.below).label("low"),
        )
        .group_by(StockLevel.part_id)
        .subquery()
    )
    query = (
        query.outerjoin(totals, totals.c.part_id == Part.id)
        .add_columns(totals.c.amount, totals.c.low)
        .order_by(Part.part_key)
    )
    rows = (
        (
            part.part_number,
            part.name,
            part.description,
            part.category,
            unit.code,
            part.manufacturer,
            part.manufacturer_part_number,
            _boolean(part.active),
            _quantity(amount or 0, unit.decimals),
            low or 0,
        )
        for part, unit, amount, low in _iterate(query)
    )
    return _response("parts.csv", PART_COLUMNS, rows)


def _iterate(query):
    yield from query.yield_per(500)


def stock(db, principal, part_id, storeroom_id, q, below_minimum):
    query = (
        ledger.stock_query(db, principal, part_id, storeroom_id, q, below_minimum)
        .outerjoin(Site, Site.id == Storeroom.site_id)
        .outerjoin(Area, Area.id == Storeroom.area_id)
        .add_columns(Site.name, Area.name)
    )
    rows = (
        (
            part.part_number,
            part.name,
            room.code,
            room.name,
            site,
            area,
            unit.code,
            _quantity(level.on_hand_milli, unit.decimals),
            _quantity(level.min_milli, unit.decimals),
            _quantity(level.reorder_milli, unit.decimals),
            _boolean(
                level.min_milli is not None and level.on_hand_milli < level.min_milli
            ),
        )
        for level, part, room, unit, site, area in _iterate(query)
    )
    return _response("stock.csv", STOCK_COLUMNS, rows)


def movements(db, principal, part_id, storeroom_id, kind, start, end, work_order_id):
    query = ledger.history_query(
        db, principal, part_id, storeroom_id, kind, start, end, work_order_id
    )
    truncated = query.order_by(None).offset(MOVEMENT_LIMIT).limit(1).first() is not None
    query = (
        query.outerjoin(Site, Site.id == Storeroom.site_id)
        .add_columns(Site.timezone)
        .limit(MOVEMENT_LIMIT)
    )
    default_zone = sitetime.zone_for_site(db, None)

    def rows():
        for movement, part, room, unit, zone_name in _iterate(query):
            utc = sitetime.utc_iso_z(movement.created_at)
            zone = ZoneInfo(zone_name) if zone_name else default_zone
            local = (
                datetime.fromisoformat(utc)
                .astimezone(zone)
                .isoformat(timespec="seconds")
            )
            yield (
                movement.id,
                utc,
                local,
                part.part_number,
                room.code,
                movement.kind,
                _quantity(movement.quantity_milli, unit.decimals),
                _quantity(movement.balance_after_milli, unit.decimals),
                unit.code,
                movement.reason,
                movement.reference,
                movement.work_order_id,
                movement.actor,
            )

    return _response("movements.csv", MOVEMENT_COLUMNS, rows(), truncated=truncated)
