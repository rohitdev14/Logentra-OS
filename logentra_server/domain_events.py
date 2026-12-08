"""Domain events shared by the core write paths and their subscribers."""

from dataclasses import dataclass, field
from typing import Any, ClassVar


@dataclass(frozen=True, slots=True, kw_only=True)
class DomainEvent:
    actor: str | None = None
    user_id: str | None = None
    quiet: bool = False
    webhook_event: ClassVar[str | None] = None


@dataclass(frozen=True, slots=True)
class ReadingOutOfRange(DomainEvent):
    webhook_event: ClassVar[str] = "out_of_range"
    reading_id: str
    equipment_id: str
    tag: str
    parameter_key: str
    parameter_label: str | None


@dataclass(frozen=True, slots=True)
class ReadingsRecorded(DomainEvent):
    reading_ids: tuple[str, ...]
    source: str


@dataclass(frozen=True, slots=True)
class WorkOrderEvent(DomainEvent):
    work_order_id: str
    at: str


@dataclass(frozen=True, slots=True)
class WorkOrderCreated(WorkOrderEvent):
    webhook_event: ClassVar[str] = "workorder.created"
    source: str
    reading_ts: str | None = None


@dataclass(frozen=True, slots=True)
class WorkOrderUpdated(WorkOrderEvent):
    webhook_event: ClassVar[str] = "workorder.updated"
    previous_status: str
    status: str


@dataclass(frozen=True, slots=True)
class WorkOrderClosed(WorkOrderEvent):
    webhook_event: ClassVar[str] = "workorder.closed"
    previous_status: str


@dataclass(frozen=True, slots=True)
class WorkOrderAssigned(WorkOrderEvent):
    webhook_event: ClassVar[str] = "workorder.assigned"
    previous_assignee_id: str | None
    assignee_id: str


@dataclass(frozen=True, slots=True)
class RecordEvent(DomainEvent):
    record_id: str
    at: str
    equipment_id: str | None
    status: str
    revision: int
    actor_name: str


@dataclass(frozen=True, slots=True)
class RecordStatusChanged(RecordEvent):
    comment: str


@dataclass(frozen=True, slots=True)
class RecordSubmitted(RecordStatusChanged):
    webhook_event: ClassVar[str] = "record.submitted"


@dataclass(frozen=True, slots=True)
class RecordApproved(RecordStatusChanged):
    webhook_event: ClassVar[str] = "record.approved"


@dataclass(frozen=True, slots=True)
class RecordReturned(RecordStatusChanged):
    webhook_event: ClassVar[str] = "record.returned"


@dataclass(frozen=True, slots=True)
class RecordPunchClosed(RecordEvent):
    webhook_event: ClassVar[str] = "record.punch_closed"
    punch_id: str
    description: str
    closed: str


@dataclass(frozen=True, slots=True)
class DocumentEvent(DomainEvent):
    document_id: str
    at: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DocumentSubmitted(DocumentEvent):
    webhook_event: ClassVar[str] = "document.submitted"


@dataclass(frozen=True, slots=True)
class DocumentStepApproved(DocumentEvent):
    webhook_event: ClassVar[str] = "document.step_approved"


@dataclass(frozen=True, slots=True)
class DocumentApproved(DocumentEvent):
    webhook_event: ClassVar[str] = "document.approved"


@dataclass(frozen=True, slots=True)
class DocumentRejected(DocumentEvent):
    webhook_event: ClassVar[str] = "document.rejected"


@dataclass(frozen=True, slots=True)
class DocumentReturned(DocumentEvent):
    webhook_event: ClassVar[str] = "document.returned"


@dataclass(frozen=True, slots=True)
class HandoverEvent(DomainEvent):
    handover_id: str
    detail: dict[str, Any]


@dataclass(frozen=True, slots=True)
class HandoverSignedOff(HandoverEvent):
    webhook_event: ClassVar[str] = "handover.signed_off"


@dataclass(frozen=True, slots=True)
class HandoverReturned(HandoverEvent):
    webhook_event: ClassVar[str] = "handover.returned"


@dataclass(frozen=True, slots=True)
class HandoverAcknowledged(HandoverEvent):
    webhook_event: ClassVar[str] = "handover.acknowledged"


@dataclass(frozen=True, slots=True)
class HandoverReminderSent(HandoverEvent):
    webhook_event: ClassVar[str] = "handover.reminder"


@dataclass(frozen=True, slots=True)
class HandoverEscalated(HandoverEvent):
    webhook_event: ClassVar[str] = "handover.escalated"


WEBHOOK_EVENT_NAMES = tuple(event_type.webhook_event for event_type in (
    ReadingOutOfRange,
    WorkOrderCreated, WorkOrderUpdated, WorkOrderClosed, WorkOrderAssigned,
    RecordSubmitted, RecordApproved, RecordReturned, RecordPunchClosed,
    DocumentSubmitted, DocumentStepApproved, DocumentApproved, DocumentRejected, DocumentReturned,
    HandoverSignedOff, HandoverReturned, HandoverAcknowledged, HandoverReminderSent, HandoverEscalated,
))
