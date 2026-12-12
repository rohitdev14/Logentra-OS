"""Events published by the reliability module."""

from dataclasses import dataclass

from logentra_server.domain_events import DomainEvent


@dataclass(frozen=True, slots=True)
class FailureRecorded(DomainEvent):
    work_order_id: str
    equipment_id: str
    failed_at: str
