"""Meter readings and elapsed-unit arithmetic for PM schedules."""

from math import isclose, isfinite, ulp

from sqlalchemy import func, select, tuple_

from logentra_server.models import Parameter, Reading


def latest_readings(db, pairs):
    """Fetch the latest accepted reading per equipment and parameter in one query."""
    if not pairs:
        return {}
    ranked = select(
        Reading.id.label("reading_id"),
        func.row_number().over(
            partition_by=(Reading.equipment_id, Reading.parameter_key),
            order_by=(Reading.ts.desc(), Reading.id.desc()),
        ).label("rank"),
    ).where(tuple_(Reading.equipment_id, Reading.parameter_key).in_(pairs), Reading.quality != "bad").subquery()
    rows = db.scalars(select(Reading).join(ranked, ranked.c.reading_id == Reading.id).where(ranked.c.rank == 1))
    return {(row.equipment_id, row.parameter_key): row for row in rows if isfinite(row.value)}


def parameters(db, pairs):
    if not pairs:
        return {}
    rows = db.scalars(select(Parameter).where(tuple_(Parameter.equipment_id, Parameter.key).in_(pairs)))
    return {(row.equipment_id, row.key): row for row in rows}


def value_and_reset(plan, raw):
    """Return a continuous value across wraps and flag other decreases as resets."""
    previous = plan.meter_last
    if previous is None:
        return raw, False
    modulus = plan.meter_rollover
    if modulus and previous >= 0 and 0 <= raw < modulus:
        previous_raw = previous % modulus
        offset = previous - previous_raw
        if isclose(raw, previous_raw, rel_tol=0, abs_tol=2 * ulp(previous)):
            return previous, False
        if raw >= previous_raw:
            return offset + raw, False
        if previous_raw >= 0.75 * modulus and raw <= 0.25 * modulus:
            return offset + modulus + raw, False
        return raw, True
    return raw, raw < previous


def observe(plan, raw):
    current, reset = value_and_reset(plan, raw)
    if not isfinite(current):
        return False
    if reset:
        remaining = plan.meter_next_due - plan.meter_last
        following = current + (remaining if remaining > 0 else plan.meter_interval)
        if isfinite(following):
            plan.meter_next_due = following
    plan.meter_last = current
    return not reset
