"""Synchronous dispatch for domain events in the caller's transaction."""

from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import Lock, local
from typing import Any, TypeVar

from logentra_server.domain_events import DomainEvent

EventT = TypeVar("EventT", bound=DomainEvent)
MAX_PUBLISH_DEPTH = 8


class PublishResult:
    def __init__(self, values: dict[str, list[Any]]) -> None:
        self._values = values

    def of(self, name: str) -> list[Any]:
        """Return this publish's non-None results for a subscriber."""
        return list(self._values.get(name, ()))


class EventBus:
    """Dispatch batches in subscriber-major order, in the given session.

    Each subscriber handles all matching events in batch order before the next
    subscriber runs. Base-class subscriptions match through the event's MRO.
    Nested publishes run immediately and collect their own results. Exceptions
    escape unchanged and the caller controls the session and transaction.
    """

    def __init__(self) -> None:
        self._subscribers: dict[str, tuple[type[DomainEvent], Callable[..., Any]]] = {}
        self._publishing = local()
        self._frozen = False

    def subscribe(
        self, event_type: type[EventT], handler: Callable[[Any, EventT], Any], *, name: str,
    ) -> None:
        if self._frozen:
            raise RuntimeError("Event bus registration is closed")
        if name in self._subscribers:
            raise ValueError(f"Duplicate event subscriber: {name}")
        self._subscribers[name] = (event_type, handler)

    def publish(self, db: Any, *events: DomainEvent) -> PublishResult:
        depth = getattr(self._publishing, "depth", 0)
        if depth >= MAX_PUBLISH_DEPTH:
            raise RuntimeError("Event bus publish depth exceeded")
        self._publishing.depth = depth + 1
        try:
            values = defaultdict(list)
            for name, (event_type, handler) in self._subscribers.items():
                for event in events:
                    if event_type in type(event).__mro__:
                        value = handler(db, event)
                        if value is not None:
                            values[name].append(value)
            return PublishResult(values)
        finally:
            self._publishing.depth = depth


_process_bus: EventBus | None = None
_process_modules: tuple | None = None
_test_bus: EventBus | None = None
_bus_lock = Lock()


def get_bus() -> EventBus:
    """Return the process bus, initializing core subscriptions once."""
    from logentra_server import modules

    global _process_bus, _process_modules
    with _bus_lock:
        if _test_bus is not None:
            return _test_bus
    enabled = modules.current()
    with _bus_lock:
        if _test_bus is not None:
            return _test_bus
        if _process_bus is None or _process_modules is not enabled:
            from logentra_server.subscribers import register_core

            bus = EventBus()
            register_core(bus)
            for manifest in enabled:
                if manifest.register_subscribers:
                    manifest.register_subscribers(bus)
            bus._frozen = True
            _process_bus, _process_modules = bus, enabled
        return _process_bus


@contextmanager
def use_bus(bus: EventBus) -> Iterator[None]:
    """Temporarily replace the process bus for a test."""
    global _test_bus
    with _bus_lock:
        previous, _test_bus = _test_bus, bus
    try:
        yield
    finally:
        with _bus_lock:
            _test_bus = previous
