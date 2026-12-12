# Domain events

Write paths publish typed events through `logentra_server.bus.get_bus()`.
Subscribers run synchronously in the caller's database session and transaction.
The caller owns commit and rollback. A subscriber exception propagates unchanged.
Webhook delivery still happens later through the existing outbox worker.

Each subscriber receives all matching events in batch order before the next
subscriber runs. This stages all `out_of_range` deliveries before automatic
work orders are created. Subscriptions match classes in the event's MRO.
Nested publishes run immediately, depth-first, and collect their own results.
An attempt to enter a ninth nested publish raises `RuntimeError`. A publish's
`result.of(name)` returns that subscriber's non-`None` values in call order.

## Event catalogue

| Event class | Webhook name | Payload source | Emitted from |
| --- | --- | --- | --- |
| `ReadingsRecorded` | — | Reading IDs and ingest source for subscribers | Reading ingest |
| `ReadingOutOfRange` | `out_of_range` | `events.oor_payload` | Reading ingest |
| `WorkOrderCreated` | `workorder.created` | Detailed work-order serializer, with reading timestamp when supplied | Work-order creation, including automatic creation |
| `WorkOrderUpdated` | `workorder.updated` | Detailed work-order serializer | Work-order updates |
| `WorkOrderClosed` | `workorder.closed` | Detailed work-order serializer | Work order transitions to closed |
| `WorkOrderAssigned` | `workorder.assigned` | Detailed work-order serializer | Assigned on creation or when a new assignee is set |
| `RecordSubmitted` | `record.submitted` | Record status, revision, actor and optional comment | Record submission |
| `RecordApproved` | `record.approved` | Record status, revision, actor and optional comment | Record approval |
| `RecordReturned` | `record.returned` | Record status, revision, actor and comment | Record return |
| `RecordPunchClosed` | `record.punch_closed` | Record metadata and punch close-out details | Approved record punch closure |
| `DocumentSubmitted` | `document.submitted` | Document metadata and route name | Document submission and resubmission |
| `DocumentStepApproved` | `document.step_approved` | Document metadata, approval step and next label when present | Document step approval |
| `DocumentApproved` | `document.approved` | Document metadata | Final document approval |
| `DocumentRejected` | `document.rejected` | Document metadata and reviewer comment | Document rejection |
| `DocumentReturned` | `document.returned` | Document metadata and reviewer comment | Document return |
| `HandoverSignedOff` | `handover.signed_off` | Handover identifiers and snapshot hash | Handover sign-off |
| `HandoverReturned` | `handover.returned` | Handover identifiers and return reason | Handover return |
| `HandoverAcknowledged` | `handover.acknowledged` | Handover identifiers and unseen item count | Handover acknowledgement |
| `HandoverReminderSent` | `handover.reminder` | Handover identifiers, lead and shift end | Notification processing |
| `HandoverEscalated` | `handover.escalated` | Handover identifiers, escalation role and reason | Notification processing or sign-off without an incoming roster |
| `PMDue` | — | PM plan and occurrence facts | Calendar or meter work order opens |
| `PMOverdue` | — | PM plan and occurrence facts | An open calendar occurrence passes its site-local due date |
| `FailureRecorded` | — | Work order, equipment, and effective failure time | A failure record changes to Yes |

Reliability counts come from failure records. Changing one record from Yes to
No and back to Yes publishes `FailureRecorded` twice and counts as one failure.
The `reliability.repeat_failure` notification uses this event to recount saved
records on the equipment and checks whether the triggering record reached the threshold.

Changing the assignee on an existing order also emits `workorder.updated`. A patch that closes the order emits `workorder.closed` instead. The PM module events have no webhook name.

Subscribe to `DomainEvent` for all events, or to a family such as
`WorkOrderEvent`, `RecordStatusChanged`, `DocumentEvent` or `HandoverEvent`.
Events carry `actor` and `user_id` when available. Treat event attributes and
their detail dictionaries as read-only.

## Subscribers

For a core subscriber, register a plain `handler(db, event)` in
`subscribers.register_core` with `bus.subscribe(EventType, handler, name="unique.name")`.
The process bus closes registration after initialization. Tests can construct a
separate bus, register handlers and install it temporarily with `use_bus`.

1. `webhooks.outbox` stages deliveries for events with a webhook name and
   `quiet=False`.
2. `workorders.auto_from_out_of_range` applies the automatic work-order rules
   regardless of `quiet`. An order created this way publishes its own event and
   can stage a `workorder.created` delivery.
3. `notifications.fanout` matches enabled notification rules and stages rendered
   messages for eligible recipients. It skips quiet events and demo mode. Its
   work runs in a savepoint, and a notification failure leaves the caller's
   transaction usable. SMTP runs in the separate notification worker.

`ReadingsRecorded` is published once per ingest with the newly inserted IDs.
Audit writes and worker scheduling stay in their existing paths. The bus has
synchronous, in-transaction subscribers only.

## Module subscribers

Enabled modules register subscribers during bus initialization, after core.
Their handlers use the same synchronous, in-transaction dispatch.
The PM module subscribes to `ReadingsRecorded` for meter plans. See [Extension modules](modules.md).

A work-order webhook body includes `work_type` in the `work_order` object. If enabled modules contribute applicable payloads, that object also includes `extensions`, keyed by extension ID. Both fields are additive.


With Reliability enabled, applicable work-order webhooks include
`extensions["reliability.failure"]` with the answer, timestamps, and selected
codes. The note stays in the scoped failure-record API. If close-out is enabled,
a blocked work-order status change returns HTTP 409 with requirements naming
the Failure panel.
