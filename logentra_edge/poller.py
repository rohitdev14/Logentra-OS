"""Independent device schedules and commissioning reads."""
import asyncio
import logging
import time
from dataclasses import dataclass

from .decode import decode
from .errors import EdgeError
from .modbus import DeviceUnavailable, ReadOnlyModbus

log = logging.getLogger(__name__)


@dataclass
class Schedule:
    due: float
    failures: int = 0


def backoff(interval, failures):
    return min(interval * 2 ** min(failures, 9), 300)


def next_due(due, interval, now):
    return due + (int((now - due) // interval) + 1) * interval


async def wait(stop, delay):
    try:
        await asyncio.wait_for(stop.wait(), max(0, delay))
    except TimeoutError:
        pass


async def poll_device(config, device, outbox, sender, stop, *, clock=time.monotonic, wall=time.time):
    connection = ReadOnlyModbus(device)
    schedule = {point.id: Schedule(clock()) for point in device.points}
    device_failures = 0
    request_at = clock()
    summary_at = clock() + 60
    successful = failed = 0
    try:
        while not stop.is_set():
            active = [point for point in device.points if not sender.suspended(point.id)]
            if not active:
                return
            point = min(active, key=lambda item: schedule[item.id].due)
            state = schedule[point.id]
            await wait(stop, min(summary_at, max(state.due, request_at)) - clock())
            if stop.is_set():
                return
            now = clock()
            if now >= summary_at:
                log.info("Device %s sampled %d points successfully, %d failed", device.id, successful, failed)
                successful = failed = 0
                summary_at = now + 60
            if now < max(state.due, request_at) or sender.suspended(point.id):
                continue
            try:
                await connection.connect()
                values = await connection.read(point.function, point.address, point.count)
                epoch_ms = int(wall() * 1000)
                _, value = decode(point, values)
            except DeviceUnavailable as error:
                connection.close()
                failed += 1
                device_failures += 1
                if device_failures == 1:
                    log.warning("Device %s unavailable: %s", device.id, error)
                interval = min(item.interval_s for item in active)
                request_at = clock() + backoff(interval, device_failures)
                continue
            except EdgeError as error:
                failed += 1
                state.failures += 1
                if state.failures == 1:
                    log.warning("Device %s point %s failed: %s", device.id, point.id, error)
                state.due = clock() + backoff(point.interval_s, state.failures)
            else:
                outbox.enqueue(config.edge_id, point, value, epoch_ms)
                successful += 1
                if state.failures:
                    log.info("Device %s point %s recovered", device.id, point.id)
                state.failures = 0
                state.due = next_due(state.due, point.interval_s, clock())
            if device_failures:
                log.info("Device %s reconnected", device.id)
                device_failures = 0
            request_at = clock() + device.request_gap_ms / 1000
    finally:
        connection.close()


async def check_device(device):
    connection = ReadOnlyModbus(device)
    rows = []
    try:
        try:
            await connection.connect()
        except EdgeError as error:
            return [(point, "-", "-", str(error)) for point in device.points]
        for index, point in enumerate(device.points):
            if index:
                await asyncio.sleep(device.request_gap_ms / 1000)
            try:
                raw, value = decode(point, await connection.read(point.function, point.address, point.count))
                rows.append((point, raw, value, "ok"))
            except EdgeError as error:
                rows.append((point, "-", "-", str(error)))
    finally:
        connection.close()
    return rows
