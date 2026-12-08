import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Lock

import pytest

from logentra_server import bus as bus_module, service, subscribers
from logentra_server.bus import EventBus, get_bus, use_bus
from logentra_server.domain_events import (
    WEBHOOK_EVENT_NAMES, DomainEvent, ReadingOutOfRange, ReadingsRecorded, WorkOrderCreated, WorkOrderEvent,
)
from logentra_server.models import AutoWorkOrderRule, Equipment, OutboundWebhook, Reading, WebhookDelivery, WorkOrder
from test_event_golden import ASSIGNMENT_GOLDEN, DOCUMENT_GOLDEN, HANDOVER_GOLDEN, INGEST_GOLDEN, RECORD_GOLDEN
from test_event_golden import fixed_workers as fixed_workers


def test_registration_and_subscriber_major_batch():
    bus = EventBus()
    calls = []
    session = object()
    first = WorkOrderCreated("wo_first", "2026-11-22T08:00:00Z", "manual")
    second = WorkOrderCreated("wo_second", first.at, "manual")

    def all_events(db, event):
        assert db is session
        calls.append(("all", event))

    def work_orders(db, event):
        assert db is session
        calls.append(("orders", event))
        return event.work_order_id

    bus.subscribe(DomainEvent, all_events, name="all")
    bus.subscribe(WorkOrderEvent, work_orders, name="orders")
    with pytest.raises(ValueError, match="Duplicate event subscriber: all"):
        bus.subscribe(WorkOrderCreated, work_orders, name="all")

    result = bus.publish(session, first, second)
    assert calls == [("all", first), ("all", second), ("orders", first), ("orders", second)]
    assert result.of("orders") == ["wo_first", "wo_second"]
    assert result.of("all") == result.of("missing") == []


def test_nested_publish_is_depth_first_with_its_own_results():
    bus = EventBus()
    calls = []
    nested_results = []
    outer = ReadingsRecorded(("rd_first",), "manual")
    inner = WorkOrderCreated("wo_first", "2026-11-22T08:00:00Z", "manual")

    def start(db, event):
        calls.append(("start", event))
        if event is outer:
            nested_results.append(bus.publish(db, inner))
        return event

    def finish(db, event):
        calls.append(("finish", event))
        return event

    bus.subscribe(DomainEvent, start, name="start")
    bus.subscribe(DomainEvent, finish, name="finish")
    result = bus.publish(None, outer)
    assert calls == [("start", outer), ("start", inner), ("finish", inner), ("finish", outer)]
    nested, = nested_results
    assert nested.of("start") == nested.of("finish") == [inner]
    assert result.of("start") == result.of("finish") == [outer]


def test_recursion_guard_resets_after_failure():
    bus = EventBus()
    event = DomainEvent()
    calls = []

    def recurse(db, event):
        calls.append(event)
        if event.actor is None:
            bus.publish(db, event)
        return event.actor

    bus.subscribe(DomainEvent, recurse, name="recursion")
    with pytest.raises(RuntimeError, match="publish depth exceeded"):
        bus.publish(None, event)
    assert calls == [event] * bus_module.MAX_PUBLISH_DEPTH
    assert bus.publish(None, DomainEvent(actor="operator")).of("recursion") == ["operator"]


def test_concurrent_default_initialization(monkeypatch):
    monkeypatch.setattr(bus_module, "_process_bus", None)
    calls = []
    register_core = subscribers.register_core
    start = Barrier(8)
    lock = Lock()

    def register(bus):
        with lock:
            calls.append(bus)
        register_core(bus)

    def fetch():
        start.wait(timeout=10)
        return get_bus()

    monkeypatch.setattr(subscribers, "register_core", register)
    with ThreadPoolExecutor(max_workers=8) as pool:
        buses = [pool.submit(fetch) for _ in range(8)]
        first = buses[0].result()
        assert all(future.result() is first for future in buses)
    assert calls == [first]
    with pytest.raises(RuntimeError, match="registration is closed"):
        first.subscribe(DomainEvent, lambda db, event: None, name="extra")


def test_use_bus_restores_previous_even_on_error():
    default = get_bus()
    outer, inner = EventBus(), EventBus()
    with use_bus(outer):
        assert get_bus() is outer
        with pytest.raises(ValueError, match="test"):
            with use_bus(inner):
                assert get_bus() is inner
                raise ValueError("test")
        assert get_bus() is outer
    assert get_bus() is default


@pytest.fixture
def reading_session(fixed_workers, client):
    factory = client.app.state.SessionLocal
    now = "2026-11-22T08:00:00Z"
    with factory.begin() as db:
        db.add(Equipment(id="eq_pump", tag="P-101", created_at=now, updated_at=now))
        db.flush()
        service.ensure_parameter(db, "eq_pump", "vibration").max_value = 5
        db.add(AutoWorkOrderRule(id="rule_pump", equipment_id="eq_pump", enabled=1, created_at=now, updated_at=now))
        db.add(OutboundWebhook(id="all", url="https://example.invalid/hook", events='["*"]', created_at=now))
    return factory


def reading(value):
    return {"equipment_id": "eq_pump", "parameter": "vibration", "value": value, "ts": "2026-11-22T08:00:00Z"}


def test_quiet_ingest_still_creates_order_and_publishes_recorded_ids(reading_session):
    bus = EventBus()
    subscribers.register_core(bus)
    recorded = []
    seen = []

    def collect(db, event):
        assert all(db.get(Reading, reading_id) is not None for reading_id in event.reading_ids)
        recorded.append(event)

    bus.subscribe(ReadingsRecorded, collect, name="recorded")
    bus.subscribe(ReadingOutOfRange, lambda db, event: seen.append(event), name="oor")
    with use_bus(bus), reading_session() as db:
        result = service.ingest_readings(db, [reading(8), reading(3)], source="demo", fire_webhooks=False)
        work_order_id, = result["work_orders"]
        assert result["webhooks"] == []
        delivery, = db.query(WebhookDelivery).all()
        assert delivery.event == "workorder.created"
        assert json.loads(delivery.payload)["work_order"]["id"] == work_order_id
    assert recorded == [ReadingsRecorded(tuple(result["ids"]), "demo", quiet=True, actor="api")]
    oor, = seen
    assert oor.quiet and oor.reading_id == result["ids"][0]


def test_exception_propagates_and_transaction_rolls_back(reading_session):
    bus = EventBus()
    subscribers.register_core(bus)
    failure = ValueError("subscriber failed")

    def fail(db, event):
        db.flush()
        assert db.query(Reading).count() == 1
        assert db.query(WorkOrder).count() == 1
        assert db.query(WebhookDelivery).count() == 2
        raise failure

    bus.subscribe(ReadingOutOfRange, fail, name="failure")
    with use_bus(bus), pytest.raises(ValueError) as caught, reading_session.begin() as db:
        service.ingest_readings(db, [reading(8)])
    assert caught.value is failure
    with reading_session() as db:
        assert db.query(Reading).count() == 0
        assert db.query(WorkOrder).count() == 0
        assert db.query(WebhookDelivery).count() == 0


def test_only_outbox_subscriber_calls_enqueue():
    root = Path(__file__).resolve().parents[1] / "logentra_server"
    assert {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if "events.enqueue(" in path.read_text(encoding="utf-8")
    } == {"subscribers.py"}


def test_webhook_event_catalogue_matches_snapshots_and_integrations():
    snapshots = (INGEST_GOLDEN, ASSIGNMENT_GOLDEN, RECORD_GOLDEN, DOCUMENT_GOLDEN, HANDOVER_GOLDEN)
    entries = (json.loads(line) for snapshot in snapshots for line in snapshot.strip().splitlines())
    assert set(WEBHOOK_EVENT_NAMES) == {entry[0] for entry in entries if len(entry) == 2}
    assert len(WEBHOOK_EVENT_NAMES) == len(set(WEBHOOK_EVENT_NAMES))
    docs = Path(__file__).resolve().parents[1] / "docs" / "integrations.md"
    section = docs.read_text(encoding="utf-8").split("## Outbound webhook events\n", 1)[1].split("\n## ", 1)[0]
    assert tuple(line.removeprefix("- `").removesuffix("`") for line in section.splitlines()
                 if line.startswith("- `")) == WEBHOOK_EVENT_NAMES
