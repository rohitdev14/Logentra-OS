"""Scoped reliability reports and site-local exports."""

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from io import StringIO
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy.orm import aliased, contains_eager, defer
from starlette.responses import StreamingResponse

from logentra_server import authz, sitetime
from logentra_server.export_safety import safe_cell
from logentra_server.models import Area, Equipment, EquipmentFieldValue, FieldDefinition, Site, WorkOrder

from . import failures, metrics
from .models import Code, Dimension, Failure, FailureCode

EXPORT_LIMIT = 50_000
FIGURES = tuple(metrics.Measure().figures())


def now():
    return datetime.now(timezone.utc)


def _timestamp(value):
    result = datetime.fromisoformat(value)
    return result.replace(tzinfo=result.tzinfo or timezone.utc).timestamp()


def _iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def _boundary(day, zone):
    return _timestamp(sitetime.local_to_utc_text(day.isoformat(), "00:00", zone))


@dataclass(frozen=True, slots=True)
class Period:
    start: date
    stop: date

    def view(self):
        return {"from": self.start.isoformat(), "to": (self.stop - timedelta(days=1)).isoformat()}

    def window(self, zone):
        return metrics.Window(_boundary(self.start, zone), _boundary(self.stop, zone))


def _period(first, last, clock, zone):
    try:
        end = date.fromisoformat(last) if last else clock.astimezone(zone).date()
        start = date.fromisoformat(first) if first else end - timedelta(days=364)
        if not 0 <= (end - start).days < 3660:
            raise ValueError
        return Period(start, end + timedelta(days=1))
    except (ValueError, OverflowError):
        raise HTTPException(400, "Choose a valid date range of up to 3660 days") from None


@dataclass(slots=True)
class Asset:
    equipment: Equipment
    site: str | None
    area: str | None
    category: str | None
    zone: ZoneInfo
    period: metrics.Window
    window: metrics.Window


@dataclass(slots=True)
class Event:
    order_id: str
    title: str
    asset: Asset
    record: metrics.Record
    codes: dict

    @property
    def downtime(self):
        interval = metrics.outage(self.record, self.asset.window)
        return interval.end - interval.start

    def view(self):
        asset, record = self.asset, self.record
        return {
            "work_order_id": self.order_id, "title": self.title,
            "equipment_id": asset.equipment.id, "equipment_tag": asset.equipment.tag,
            "site_id": asset.equipment.site_id, "area_id": asset.equipment.area_id,
            "site": asset.site, "area": asset.area,
            "failed_at": _iso(record.failed_at),
            "restored_at": _iso(record.restored_at) if record.restored_at is not None else None,
            "downtime_minutes": round(self.downtime / 60, 2), "open": record.restored_at is None,
            "codes": self.codes,
        }


@dataclass(slots=True)
class Report:
    period: Period
    counters: dict
    assets: dict
    events: list
    dimensions: list

    def measures(self, group_by):
        by_asset = defaultdict(list)
        for item in self.events:
            by_asset[item.asset.equipment.id].append(item.record)
        total, grouped = [], defaultdict(list)
        for identifier, asset in self.assets.items():
            records = by_asset[identifier]
            value = metrics.measure(asset.window, records)
            total.append(value)
            equipment = asset.equipment
            if group_by == "month":
                for name, window in _months(asset.window, asset.zone):
                    grouped[(name, name)].append(metrics.measure(window, records))
            else:
                group = {
                    "equipment": (identifier, equipment.tag), "category": (asset.category, asset.category),
                    "area": (equipment.area_id, asset.area), "site": (equipment.site_id, asset.site),
                }[group_by]
                grouped[group].append(value)
        groups = [{"key": key, "label": label or "Unassigned", **metrics.pool(rows).figures()}
                  for (key, label), rows in sorted(grouped.items(), key=lambda item: (
                      (item[0][1] or "").casefold(), item[0][0] or "",
                  ))]
        return {"period": self.period.view(), "counters": self.counters,
                "total": metrics.pool(total).figures(), "groups": groups}


def _months(window, zone):
    start = window.start
    while start < window.end:
        day = datetime.fromtimestamp(start, zone).date()
        month = day.replace(day=1)
        following = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
        end = min(window.end, _boundary(following, zone))
        yield month.isoformat()[:7], metrics.Window(start, end)
        start = end


def load(db, principal, first=None, last=None, site_id=None, area_id=None, category=None, equipment_id=None):
    clock = now()
    install_zone = sitetime.zone_for_site(db, None)
    period = _period(first, last, clock, install_zone)
    tracking = _timestamp(failures.settings(db)["tracking_start"])
    category = (category or "").strip().casefold()
    category_fields = db.query(EquipmentFieldValue.equipment_id, EquipmentFieldValue.value).join(
        FieldDefinition, FieldDefinition.id == EquipmentFieldValue.field_id,
    ).filter(FieldDefinition.key == "category").subquery()
    eq = (db.query(Equipment, Site.name, Area.name, category_fields.c.value)
          .outerjoin(Site, Site.id == Equipment.site_id).outerjoin(Area, Area.id == Equipment.area_id)
          .outerjoin(category_fields, category_fields.c.equipment_id == Equipment.id))
    eq = authz.scope_query(eq, Equipment, principal)
    for field, value in ((Equipment.site_id, site_id), (Equipment.area_id, area_id), (Equipment.id, equipment_id)):
        if value:
            eq = eq.filter(field == value)
    # Populate Equipment.site in the same query so zone lookup never lazy-loads.
    assets = {}
    for equipment, site, area, cat in eq.options(contains_eager(Equipment.site)):
        if category and (cat or "").strip().casefold() != category:
            continue
        zone = sitetime.zone_for_equipment(db, equipment)
        bounds = period.window(zone)
        assets[equipment.id] = Asset(equipment, site, area, (cat or "").strip() or None, zone, bounds,
                                     metrics.observation(bounds, tracking, _timestamp(equipment.created_at),
                                                         clock.timestamp()))
    orders = authz.scope_evidence(db, db.query(WorkOrder), WorkOrder, principal).filter(
        WorkOrder.work_type == "corrective",
    )
    if equipment_id:
        orders = orders.filter(WorkOrder.equipment_id == equipment_id)
    order_ids = orders.with_entities(WorkOrder.id).subquery()
    parent = aliased(Code)
    linked_codes = defaultdict(dict)
    for identifier, dimension, code, group in (db.query(FailureCode.work_order_id, FailureCode.dimension_key, Code, parent.label)
            .join(Code, Code.id == FailureCode.code_id).outerjoin(parent, parent.id == Code.parent_id)
            .join(order_ids, order_ids.c.id == FailureCode.work_order_id)):
        linked_codes[identifier][dimension] = {"id": code.id, "code": code.code, "label": code.label, "group": group}
    dimensions = db.query(Dimension).filter_by(active=1).order_by(Dimension.sort_order, Dimension.key).all()
    required = {row.key for row in dimensions if row.required}
    counters = dict.fromkeys(("unanswered", "uncoded", "invalid", "unlinked"), 0)
    events = []
    for order, row, site in (orders.with_entities(WorkOrder, Failure, Site)
            .outerjoin(Failure, Failure.work_order_id == WorkOrder.id)
            .outerjoin(Site, Site.id == WorkOrder.site_id).options(defer(Failure.note))):
        created = _timestamp(order.created_at)
        if not order.equipment_id:
            if (category or equipment_id or (site_id and site_id != order.site_id)
                    or (area_id and area_id != order.area_id)):
                continue
            zone = ZoneInfo(site.timezone) if site and site.timezone else install_zone
            window = period.window(zone)
            counters["unlinked"] += window.start <= created < window.end
            continue
        asset = assets.get(order.equipment_id)
        if asset is None:
            continue
        if (order.status in ("done", "closed") and (row is None or row.is_failure is None)
                and asset.period.start <= created < asset.period.end):
            counters["unanswered"] += 1
        if row is None:
            continue
        resolved = failures._resolve(order, row, {}, None)
        failed, restored = resolved["failed_at_effective"], resolved["restored_at_effective"]
        record = metrics.Record(_timestamp(failed), _timestamp(restored) if restored else None,
                                is_failure=resolved["is_failure"], kind=row.kind)
        accepted, invalid = metrics.classify([record], asset.window)
        counters["invalid"] += invalid
        if accepted:
            codes = linked_codes[order.id]
            counters["uncoded"] += bool(required - codes.keys())
            events.append(Event(order.id, order.title, asset, record, codes))
    events.sort(key=lambda item: (item.record.failed_at, item.order_id), reverse=True)
    return Report(period, counters, assets, events, dimensions)


def pareto(report, dimension, by):
    grouped = defaultdict(list)
    for item in report.events:
        code = item.codes.get(dimension)
        grouped[code["id"] if code else None].append(item)
    rows = []
    for identifier, items in grouped.items():
        code = items[0].codes.get(dimension)
        rows.append({"id": identifier, "code": code["code"] if code else "uncoded",
                     "label": code["label"] if code else "Uncoded", "group": code["group"] if code else None,
                     "failures": len(items), "downtime_hours": round(sum(item.downtime for item in items) / 3600, 2)})
    if None not in grouped:
        rows.append({"id": None, "code": "uncoded", "label": "Uncoded", "group": None, "failures": 0, "downtime_hours": 0.0})
    field = "failures" if by == "count" else "downtime_hours"
    rows.sort(key=lambda item: (-item[field], item["code"]))
    top = rows[:20]
    if all(row["id"] is not None for row in top):
        top = sorted([*top[:19], next(row for row in rows if row["id"] is None)],
                     key=lambda item: (-item[field], item["code"]))
    return {"period": report.period.view(), "counters": report.counters, "items": top}


def csv_response(name, heading, rows, count):
    def generate():
        yield "\ufeff"
        buffer = StringIO()
        writer = csv.writer(buffer)
        writer.writerow(safe_cell(value) for value in heading)
        yield buffer.getvalue()
        for row in rows:
            buffer.seek(0)
            buffer.truncate()
            writer.writerow(safe_cell(value) for value in row)
            yield buffer.getvalue()

    headers = {"Content-Disposition": f'attachment; filename="{name}.csv"'}
    if count > EXPORT_LIMIT:
        headers["X-Logentra-Truncated"] = "1"
    return StreamingResponse(generate(), media_type="text/csv; charset=utf-8", headers=headers)


def failures_csv(report):
    dimensions = [item.key for item in report.dimensions]
    heading = ["work_order_id", "equipment_tag", "site", "area", "failed_at_utc", "restored_at_utc",
               "failed_at_local", "restored_at_local", "downtime_minutes"]
    heading += [f"{dim}_{field}" for dim in dimensions for field in ("code", "label")]

    def rows():
        for item in report.events[:EXPORT_LIMIT]:
            row = item.view()
            times = [row["failed_at"], row["restored_at"]]
            local = [" ".join(sitetime.utc_text_to_local(value, item.asset.zone)) if value else None for value in times]
            yield [row["work_order_id"], row["equipment_tag"], row["site"], row["area"], *times, *local,
                   row["downtime_minutes"],
                   *(row["codes"].get(dim, {}).get(field) for dim in dimensions for field in ("code", "label"))]

    return csv_response("reliability-failures", heading, rows(), len(report.events))


def metrics_csv(report, group_by):
    groups = report.measures(group_by)["groups"]
    fields = ("key", "label", *FIGURES)
    rows = ((group[field] for field in fields) for group in groups[:EXPORT_LIMIT])
    return csv_response("reliability-metrics", fields, rows, len(groups))
