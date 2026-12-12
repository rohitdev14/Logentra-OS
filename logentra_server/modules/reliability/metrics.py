"""Pure calendar-window calculations. Instants and durations are in UTC seconds."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Window:
    start: float
    end: float


@dataclass(frozen=True, slots=True)
class Record:
    failed_at: float
    restored_at: float | None = None
    corrective: bool = True
    linked: bool = True
    is_failure: bool | None = True
    kind: str = "failure"


@dataclass(frozen=True, slots=True)
class Measure:
    failures: int = 0
    restored_failures: int = 0
    window: float = 0
    downtime: float = 0
    restored_duration: float = 0

    @property
    def operating(self):
        return max(0, self.window - self.downtime)

    def figures(self):
        n, m, operating = self.failures, self.restored_failures, self.operating
        return {
            "failures": n, "restored_failures": m, "open_failures": n - m,
            "downtime_hours": round(self.downtime / 3600.0, 2),
            "operating_hours": round(operating / 3600.0, 2),
            "window_hours": round(self.window / 3600.0, 2),
            "mtbf_hours": round(operating / n / 3600, 2) if n else None,
            "mttr_hours": round(self.restored_duration / m / 3600, 2) if m else None,
            "availability": round(operating / self.window, 4) if self.window else None,
            "low_sample": n < 3, "mttr_low_sample": m < 3,
        }


def observation(period, tracking_start, created_at, now):
    return Window(max(period.start, tracking_start, created_at), min(period.end, now))


def classify(records, window):
    accepted, invalid = [], 0
    for record in records:
        if (not record.corrective or not record.linked or record.is_failure is not True
                or record.kind != "failure" or not window.start <= record.failed_at < window.end):
            continue
        if record.restored_at is not None and record.restored_at < record.failed_at:
            invalid += 1
        else:
            accepted.append(record)
    return accepted, invalid


def outage(record, window):
    start = max(window.start, record.failed_at)
    end = min(window.end, record.restored_at) if record.restored_at is not None else window.end
    return Window(start, max(start, end))


def _union(windows):
    total = 0
    end = float("-inf")
    for window in sorted(windows, key=lambda row: (row.start, row.end)):
        total += max(0, window.end - max(end, window.start))
        end = max(end, window.end)
    return total


def measure(window, records):
    """Measure prequalified records, including outages carried into a month."""
    counted = [row for row in records if window.start <= row.failed_at < window.end]
    restored = [row.restored_at - row.failed_at for row in counted if row.restored_at is not None]
    return Measure(len(counted), len(restored), max(0, window.end - window.start),
                   _union(outage(row, window) for row in records), sum(restored))


def pool(measures):
    measures = list(measures)
    return Measure(sum(row.failures for row in measures), sum(row.restored_failures for row in measures),
                   sum(row.window for row in measures), sum(row.downtime for row in measures),
                   sum(row.restored_duration for row in measures))
