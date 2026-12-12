from datetime import date
from zoneinfo import ZoneInfo

import pytest

from logentra_server.modules.reliability.metrics import Record, Window, classify, measure, observation, pool
from logentra_server.modules.reliability.reports import _boundary, _months


HOUR = 3600


def test_worked_example_and_empty_sample():
    window = Window(0, 2160 * HOUR)
    failures = [Record(start * HOUR, (start + 6) * HOUR) for start in (10, 100)]
    assert measure(window, failures).figures() == {
        "failures": 2, "restored_failures": 2, "open_failures": 0,
        "window_hours": 2160, "downtime_hours": 12, "operating_hours": 2148,
        "mtbf_hours": 1074, "mttr_hours": 6, "availability": 0.9944,
        "low_sample": True, "mttr_low_sample": True,
    }
    empty = measure(window, []).figures()
    assert (empty["operating_hours"], empty["mtbf_hours"], empty["mttr_hours"], empty["availability"]) == (
        2160, None, None, 1,
    )
    assert measure(Window(1, 0), []).figures()["availability"] is None


def test_window_exclusions_invalid_and_unrestored():
    period = Window(0, 24 * HOUR)
    assert observation(period, HOUR, 2 * HOUR, 22 * HOUR) == Window(2 * HOUR, 22 * HOUR)
    window = observation(period, 3 * HOUR, 2 * HOUR, 22 * HOUR)
    accepted, invalid = classify([
        Record(2 * HOUR), Record(22 * HOUR), Record(4 * HOUR, HOUR),
        Record(4 * HOUR, linked=False), Record(4 * HOUR, corrective=False),
        Record(4 * HOUR, is_failure=False), Record(4 * HOUR, is_failure=None),
        Record(4 * HOUR, kind="other"), Record(10 * HOUR),
    ], window)
    assert invalid == 1
    figures = measure(window, accepted).figures()
    assert (figures["failures"], figures["open_failures"], figures["mttr_hours"]) == (1, 1, None)
    assert (figures["downtime_hours"], figures["operating_hours"], figures["mtbf_hours"]) == (12, 7, 7)


def test_pool_weights_hours_and_counts_and_keeps_unclipped_restoration():
    first = measure(Window(0, 24 * HOUR), [
        Record(HOUR, 5 * HOUR), Record(3 * HOUR, 6 * HOUR), Record(20 * HOUR, 28 * HOUR),
    ])
    second = measure(Window(0, 12 * HOUR), [Record(HOUR, 3 * HOUR)])
    assert first.downtime == 9 * HOUR
    assert not first.figures()["low_sample"] and not first.figures()["mttr_low_sample"]
    figures = pool([first, second]).figures()
    assert (figures["mtbf_hours"], figures["mttr_hours"], figures["availability"]) == (6.25, 4.25, .6944)


@pytest.mark.parametrize("start,stop,hours", [
    ("2026-03-08", "2026-03-09", 23), ("2026-11-01", "2026-11-02", 25),
])
def test_site_local_days_respect_dst(start, stop, hours):
    zone = ZoneInfo("America/New_York")
    bounds = Window(_boundary(date.fromisoformat(start), zone), _boundary(date.fromisoformat(stop), zone))
    assert measure(bounds, []).figures()["window_hours"] == hours


def test_months_carry_an_outage_across_the_boundary():
    zone = ZoneInfo("America/New_York")
    bounds = Window(_boundary(date(2026, 1, 31), zone), _boundary(date(2026, 2, 2), zone))
    records = [Record(bounds.start + 20 * HOUR, bounds.start + 28 * HOUR)]
    segments = list(_months(bounds, zone))
    assert [name for name, _ in segments] == ["2026-01", "2026-02"]
    buckets = [measure(window, records) for _, window in segments]
    assert [value.failures for value in buckets] == [1, 0]
    assert [value.downtime for value in buckets] == [4 * HOUR, 4 * HOUR]
    assert pool(buckets) == measure(bounds, records)
