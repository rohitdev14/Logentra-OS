"""Declarative templates for ordinary notification rules."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class PresetSlot:
    key: str
    title: str
    kinds: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PresetRule:
    type_key: str
    audience: Literal["role", "dynamic", "room"]
    target: str
    slot: str
    mode: Literal["immediate", "digest"] = "immediate"
    throttle_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class NotificationPreset:
    key: str
    title: str
    description: str
    module: str
    slots: tuple[PresetSlot, ...]
    rules: tuple[PresetRule, ...]

    def __post_init__(self):
        slot_keys = {slot.key for slot in self.slots}
        if "inbox" in slot_keys or len(slot_keys) != len(self.slots):
            raise ValueError("Duplicate or reserved notification preset slot")
        if any(rule.slot not in slot_keys | {"inbox"} for rule in self.rules):
            raise ValueError("Unknown notification preset slot")


DIGEST_SCHEDULE = "The digest uses the installation’s digest time, 07:00 in the site time zone by default."

CORE_PRESETS = (
    NotificationPreset(
        "inbox_basics", "Inbox basics",
        "Send assignments, PM notices, and handover escalations to the in-app inbox.", "core", (),
        (
            PresetRule("workorder.assigned", "dynamic", "assignee", "inbox"),
            PresetRule("pm.due", "dynamic", "assignee", "inbox"),
            PresetRule("pm.overdue", "role", "supervisor", "inbox"),
            PresetRule("handover.escalated", "dynamic", "escalation_role", "inbox"),
        ),
    ),
    NotificationPreset(
        "maintenance_email", "Maintenance email",
        "Email assignments and overdue PM immediately, and group due PM and new work orders in an email digest. "
        + DIGEST_SCHEDULE,
        "core", (PresetSlot("email", "Immediate email channel", ("email",)),
                 PresetSlot("digest", "Digest email channel", ("email",))),
        (
            PresetRule("workorder.assigned", "dynamic", "assignee", "email"),
            PresetRule("pm.overdue", "dynamic", "assignee", "email"),
            PresetRule("pm.due", "role", "supervisor", "digest", "digest"),
            PresetRule("workorder.created", "role", "supervisor", "digest", "digest"),
        ),
    ),
    NotificationPreset(
        "daily_summary", "Daily summary",
        "Send a daily summary to supervisors and technicians by email or in-app inbox. " + DIGEST_SCHEDULE,
        "core", (PresetSlot("digest", "Daily summary channel", ("email", "inbox")),),
        tuple(PresetRule("digest.daily", "role", role, "digest") for role in ("supervisor", "technician")),
    ),
    NotificationPreset(
        "plant_chat", "Plant chat room",
        "Post out-of-range readings, handover escalations, overdue PM, and new work orders to a shared chat room.",
        "core", (PresetSlot("room", "Chat room channel", ("slack", "teams", "google_chat", "webhook")),),
        tuple(PresetRule(key, "room", "-", "room") for key in
              ("out_of_range", "handover.escalated", "pm.overdue", "workorder.created")),
    ),
)
