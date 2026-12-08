"""Calendar arithmetic using the equipment's site wall clock."""

from calendar import monthrange
from datetime import UTC, date, datetime, timedelta

from logentra_server import sitetime


def utc_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def in_zone(value: str, zone) -> datetime:
    return datetime.fromisoformat(sitetime.utc_iso_z(value)).astimezone(zone)


def date_passed(due_at: str, now: datetime, zone) -> bool:
    return in_zone(due_at, zone).date() < now.astimezone(zone).date()


def from_wall(value: datetime, zone) -> str:
    utc = sitetime.local_to_utc_text(value.date().isoformat(), value.time().isoformat(), zone)
    return sitetime.utc_iso_z(utc)


def parse_due(value: str, zone) -> tuple[str, str]:
    """Interpret dates and naive timestamps in the site zone."""
    if len(value) == 10:
        local = datetime.combine(date.fromisoformat(value), datetime.min.time())
    else:
        local = datetime.fromisoformat(value)
    if local.tzinfo is not None:
        instant = utc_text(local)
        local = in_zone(instant, zone).replace(tzinfo=None)
    else:
        instant = from_wall(local, zone)
    return instant, local.isoformat(timespec="seconds")


def shift_slot(wall: datetime, count: int, unit: str, *, anchor_day: int) -> datetime:
    if unit == "month":
        year, month = divmod(wall.year * 12 + wall.month - 1 + count, 12)
        return wall.replace(year=year, month=month + 1, day=min(anchor_day, monthrange(year, month + 1)[1]))
    return wall + timedelta(days=count * (7 if unit == "week" else 1))


def next_fixed(plan, zone) -> str:
    anchor = datetime.fromisoformat(plan.anchor_local)
    due = in_zone(plan.next_due_at, zone).replace(tzinfo=None)
    # Keep the original local time even if the current slot fell in a DST gap.
    wall = datetime.combine(due.date(), anchor.time())
    return from_wall(shift_slot(wall, plan.interval_count, plan.interval_unit, anchor_day=anchor.day), zone)


def next_floating(plan, closed_at: str, zone, *, periods: int = 1) -> str:
    wall = in_zone(closed_at, zone).replace(tzinfo=None)
    return from_wall(shift_slot(wall, plan.interval_count * periods, plan.interval_unit, anchor_day=wall.day), zone)


def lead_reached(due_at: str, lead_days: int, now: datetime, zone) -> bool:
    if not lead_days:
        return now >= datetime.fromisoformat(due_at)
    local = in_zone(due_at, zone).replace(tzinfo=None)
    # Calendar days can be shorter or longer than 24 hours.
    try:
        lead = local - timedelta(days=lead_days)
        return now >= datetime.fromisoformat(from_wall(lead, zone))
    except OverflowError:
        return True
