import json
import logging
import ssl
from dataclasses import replace

import httpx
import pytest

from logentra_edge.config import load_connection
from logentra_edge.outbox import Outbox
from logentra_edge.sender import Sender
from test_edge_config import config, point_map  # noqa: F401


def result(readings, *, duplicate=False):
    return httpx.Response(200, json={"results": [
        {"reading": {"idempotency_key": row["idempotency_key"]}, "duplicate": duplicate} for row in readings
    ]})


@pytest.fixture
def delivery(config):
    clock = [1700000000.0]
    config = replace(config, batch_size=8, max_rows=10)
    store = Outbox(config, now=lambda: clock[0])
    point = config.devices[0].points[0]
    connection = load_connection({"LOGENTRA_URL": "https://example.invalid", "LOGENTRA_TOKEN": "lbk_fixture"})
    clients = []

    def sender(handler, **options):
        client = httpx.Client(base_url=connection.url, transport=httpx.MockTransport(handler))
        clients.append(client)
        return Sender(replace(connection, **options), config, store, client, monotonic=lambda: clock[0])

    def add(count=1):
        for i in range(count):
            store.enqueue(config.edge_id, point, float(i), int(clock[0] * 1000) + i)

    yield store, clock, sender, add
    for client in clients:
        client.close()
    store.close()


def test_partial_and_duplicate_acknowledgment(delivery):
    store, _, sender, add = delivery
    add(3)
    requests = []

    def handle(request):
        requests.append(request.content)
        data = json.loads(request.content)
        if request.url.path.endswith("/bulk"):
            return result(data["readings"][:1], duplicate=True)
        if data["value"] == 1:
            return httpx.Response(201, json={})
        return httpx.Response(400, json={"detail": {"skipped_items": [{"reason": "unknown_equipment"}]}})

    rows = store.due(3)
    sender(handle).flush()
    assert requests[1:] == [row.payload.encode() for row in rows[1:]]
    assert store.status()["depth"] == 0
    assert store.status()["last_push_at"] is not None
    with store.transaction() as db:
        assert db.execute("SELECT reason FROM dead").fetchone() == ("unknown_equipment",)


@pytest.mark.parametrize("code", [400, 403, 404, 409, 413, 422])
def test_bisect_and_isolate_bad_row(delivery, code):
    store, _, sender, add = delivery
    add(4)
    avoided = []

    def handle(request):
        if request.url.path == "/api/auth/me":
            return httpx.Response(200, json={"permissions": ["readings.write"]})
        rows = json.loads(request.content)["readings"]
        if any(row["value"] == 1 for row in rows):
            return httpx.Response(code, json={"detail": "invalid lbk_echo\n" + "x" * 500})
        avoided.extend(row["value"] for row in rows)
        return result(rows)

    worker = sender(handle)
    worker.flush()
    assert avoided == [0, 2, 3]
    assert store.status()["depth"] == 0
    with store.transaction() as db:
        status, detail = db.execute("SELECT http_status, detail FROM dead").fetchone()
    assert status == code and len(detail) == 400 and "lbk_echo" not in detail and "\n" not in detail
    if code == 413:
        assert worker.batch_size == 1


@pytest.mark.parametrize("code", [400, 422])
def test_non_json_single_rejection(delivery, code, caplog):
    store, _, sender, add = delivery
    add(1)
    calls = []

    def handle(request):
        calls.append(request.url.path)
        return httpx.Response(code, text="<h1>lbk_fixture rejected</h1>")

    worker = sender(handle)
    worker.flush()
    worker.flush()
    assert len(calls) == 1
    assert store.status()["depth"] == 0
    with store.transaction() as db:
        assert db.execute("SELECT http_status, detail FROM dead").fetchall() == [
            (code, "No details provided"),
        ]
    assert "lbk_fixture" not in caplog.text


def test_non_json_413_reduces_batch(delivery):
    store, _, sender, add = delivery
    add(4)
    sizes = []

    def handle(request):
        rows = json.loads(request.content)["readings"]
        sizes.append(len(rows))
        if len(rows) > 2:
            return httpx.Response(413, text="Request too large")
        return result(rows)

    worker = sender(handle)
    original_size = worker.batch_size
    worker.flush()
    assert sizes == [4, 2, 2]
    assert worker.batch_size < original_size
    assert store.status()["depth"] == store.status()["dead_letter_count"] == 0


def test_duplicate_timestamp_warning_is_rate_limited(config, caplog):
    clock = [0.0]
    point = config.devices[0].points[0]
    store = Outbox(config, monotonic=lambda: clock[0])
    try:
        for timestamp in (100, 100, 99, 98):
            store.enqueue(config.edge_id, point, 1, timestamp)
        assert store.status()["depth"] == 1
        assert store.status()["duplicate_total"] == 3
        message = "timestamp was not newer than its last queued sample"
        assert caplog.text.count(message) == 1
        clock[0] += 60
        store.enqueue(config.edge_id, point, 1, 97)
        assert caplog.text.count(message) == 2
        assert store.status()["depth"] == 1
        assert store.status()["duplicate_total"] == 4
    finally:
        store.close()


@pytest.mark.parametrize("code", [401, 403])
@pytest.mark.parametrize("html", [False, True])
def test_rejected_credentials_are_retained(delivery, code, html, caplog):
    store, clock, sender, add = delivery
    add(3)
    calls = []

    def handle(request):
        calls.append(request.url.path)
        if request.url.path == "/api/auth/me":
            return httpx.Response(200, json={"permissions": ["readings.read"]})
        if html:
            return httpx.Response(code, text="<h1>lbk_fixture authorization leaked</h1>")
        return httpx.Response(code, json={"detail": "lbk_fixture authorization leaked"})

    worker = sender(handle)
    worker.flush()
    clock[0] += 60
    worker.flush()
    assert len(calls) == (2 if code == 403 else 1)
    assert store.status()["depth"] == 3 and store.status()["dead_letter_count"] == 0
    assert "create a new key and restart" in caplog.text
    assert "lbk_fixture" not in caplog.text


@pytest.mark.parametrize("failure", [408, 429, 500, "timeout", "connect", "tls", "redirect", "oversized", "invalid"])
def test_retry_uses_identical_bytes(delivery, failure, caplog):
    store, clock, sender, add = delivery
    add(2)
    bodies = []

    def handle(request):
        bodies.append(request.content)
        if len(bodies) > 1:
            return result(json.loads(request.content)["readings"], duplicate=True)
        if isinstance(failure, int):
            return httpx.Response(failure)
        if failure == "timeout":
            raise httpx.ReadTimeout("lbk_fixture")
        if failure == "connect":
            raise httpx.ConnectError("lbk_fixture")
        if failure == "tls":
            try:
                raise ssl.SSLCertVerificationError("lbk_fixture")
            except ssl.SSLError:
                raise httpx.ConnectError("connect")
        if failure == "redirect":
            return httpx.Response(307, headers={"location": "https://example.invalid/redirect"})
        if failure == "oversized":
            return httpx.Response(200, content=b"x" * (2 * 1024 * 1024 + 1))
        return httpx.Response(200, content=b"no")

    worker = sender(handle)
    worker.flush()
    assert store.status()["depth"] == 2 and len(bodies) == 1
    clock[0] += 2
    worker.flush()
    assert len(bodies) == 2 and bodies[0] == bodies[1]
    assert store.status()["depth"] == 0 and store.status()["dead_letter_count"] == 0
    if failure == "tls":
        assert "TLS verification failed" in caplog.text
    assert "lbk_fixture" not in caplog.text


def test_per_point_suspension(delivery, caplog):
    store, _, sender, add = delivery
    add(5)
    worker = sender(lambda request: httpx.Response(422, json={"detail": "invalid unit"}))
    worker.flush()
    assert worker.suspended("p101-flow")
    assert store.status()["suspended_points"] == ["p101-flow"]
    assert store.status()["dead_letter_count"] == 5
    assert "suspended" in caplog.text


def test_buffer_bounded_outage_and_recovery(delivery):
    store, clock, sender, add = delivery
    outage = True
    delivered = []

    def handle(request):
        if outage:
            return httpx.Response(503)
        readings = json.loads(request.content)["readings"]
        delivered.extend(row["idempotency_key"] for row in readings)
        return result(readings)

    worker = sender(handle)
    for _hour in range(24):
        add(4)
        worker.flush()
        assert store.status()["depth"] <= 10
        clock[0] += 3600
    expected = [row.idem_key for row in store.due(10)]
    assert len(expected) == 10 and store.status()["dropped_total"] == 86
    outage = False
    worker.flush()
    worker.flush()
    assert delivered == expected
    assert store.status()["depth"] == 0


def test_age_restart_dedup_and_dead_cap(config):
    clock = [1700000000.0]
    config = replace(config, max_age_days=1, max_rows=1100)
    point = config.devices[0].points[0]
    store = Outbox(config, now=lambda: clock[0])
    store.enqueue(config.edge_id, point, 1, 1)
    clock[0] += 86401
    store.enqueue(config.edge_id, point, 2, 2)
    store.close()
    store = Outbox(config, now=lambda: clock[0])
    try:
        assert store.status()["dropped_total"] == 1
        assert [json.loads(row.payload)["value"] for row in store.due(10)] == [2]
        store.enqueue(config.edge_id, point, 9, 2)
        assert store.status()["duplicate_total"] == 1
        for index in range(3, 1005):
            store.enqueue(config.edge_id, point, 1, index)
        for row in store.due(1100):
            store.dead_letter(row, "invalid_value", 400, "invalid")
        assert store.status()["dead_letter_count"] == 1000
    finally:
        store.close()


def test_startup_broad_modes_cleartext_and_date(delivery, caplog):
    store, _, sender, _ = delivery

    def handle(request):
        if request.url.path == "/api/auth/me":
            return httpx.Response(200, json={"mode": "open", "permissions": ["readings.write", "users.manage"]})
        return httpx.Response(200, headers={"date": "Fri, 01 Jan 1999 00:00:00 GMT"}, json={"version": "0.8.2"})

    from logentra_edge.errors import EdgeError
    with pytest.raises(EdgeError, match="can do more"):
        sender(handle).startup()
    with caplog.at_level(logging.INFO):
        sender(handle, allow_broad=True, cleartext=True).startup()
    assert "clear text" in caplog.text and "Broad token override" in caplog.text
    assert "0.8.2" in caplog.text and store.status()["last_skew_s"] < 0


def test_bulk_ack_breaks_rejection_streak_in_input_order(delivery):
    store, _, sender, add = delivery
    add(6)

    def handle(request):
        if request.url.path.endswith("/bulk"):
            return result(json.loads(request.content)["readings"][3:4])
        return httpx.Response(400, json={"detail": {"skipped_items": [{"reason": "unknown_equipment"}]}})

    worker = sender(handle)
    worker.flush()
    assert store.status()["dead_letter_count"] == 5
    assert not worker.suspended("p101-flow")


def test_restart_delivers_stored_payload(config):
    point = config.devices[0].points[0]
    store = Outbox(config)
    store.enqueue(config.edge_id, point, 5.5, 1700000000000)
    wire = store.due(1)[0].payload.encode()
    store.close()
    store = Outbox(config)
    connection = load_connection({"LOGENTRA_URL": "https://example.invalid", "LOGENTRA_TOKEN": "lbk_fixture"})

    def handle(request):
        assert request.content == b'{"readings":[' + wire + b"]}"
        return result(json.loads(request.content)["readings"])

    try:
        with httpx.Client(base_url=connection.url, transport=httpx.MockTransport(handle)) as client:
            Sender(connection, config, store, client).flush()
        assert store.status()["depth"] == 0
    finally:
        store.close()


@pytest.mark.parametrize("count", [1, 3, 5])
def test_all_skipped_bulk_without_results(delivery, count):
    store, clock, sender, add = delivery
    add(count)
    calls = []

    def handle(request):
        calls.append(request.url.path)
        payload = json.loads(request.content)
        if request.url.path.endswith("/bulk"):
            readings = payload["readings"]
            if len(calls) > 1:
                return result(readings)
            return httpx.Response(200, json={
                "added": 0, "skipped": len(readings),
                "skipped_items": [{"reason": "unknown_equipment", "item": row} for row in readings],
            })
        return httpx.Response(400, json={"detail": {
            "added": 0, "skipped": 1, "skipped_items": [{"reason": "unknown_equipment", "item": payload}],
        }})

    worker = sender(handle)
    worker.flush()
    assert calls == ["/api/readings/bulk", *(["/api/readings"] * count)]
    status = store.status()
    assert status["depth"] == 0
    assert status["dead_letter_count"] == count
    assert status["last_push_at"] is None
    assert worker.suspended("p101-flow") == (count == 5)
    with store.transaction() as db:
        assert db.execute("SELECT reason FROM dead").fetchall() == [("unknown_equipment",)] * count

    clock[0] += 0.1
    add()
    worker.flush()
    assert calls[-1] == "/api/readings/bulk"
    assert len(calls) == count + 2
    assert store.status()["depth"] == 0
    assert store.status()["last_push_at"] == clock[0]


@pytest.mark.parametrize("results", [None, {}, "invalid"])
def test_present_invalid_bulk_results_remain_retryable(delivery, results):
    store, _, sender, add = delivery
    add()
    calls = []

    def handle(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"results": results})

    sender(handle).flush()
    assert calls == ["/api/readings/bulk"]
    assert store.status()["depth"] == 1
    assert store.status()["dead_letter_count"] == 0
    assert not store.due(1)
