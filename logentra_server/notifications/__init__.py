"""Public registration contracts and transaction-safe notification entry points."""

import logging
import os
from contextlib import contextmanager
from dataclasses import dataclass
from html import escape
from threading import Lock
from types import MappingProxyType
from urllib.parse import urlsplit

from logentra_server import modules
from logentra_server.domain_events import DomainEvent
from logentra_server.models import Setting

from .chat import CHAT_CHANNELS
from .email import EMAIL
from .inbox import INBOX
from .presets import CORE_PRESETS, NotificationPreset, PresetRule, PresetSlot
from .types import (
    CORE_SECTIONS, CORE_TYPES, DAILY_DIGEST, SECRET_ENV, DigestSection, Draft, Message,
    NotificationChannel, NotificationType,
)

__all__ = ["NotificationPreset", "PresetRule", "PresetSlot", "DigestSection", "Draft", "Message", "NotificationChannel", "NotificationType", "notify", "registry"]
log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Registry:
    types: MappingProxyType
    channels: MappingProxyType
    sections: MappingProxyType
    presets: MappingProxyType


def _index(entries):
    result = {}
    for entry in entries:
        if entry.key in result:
            raise ValueError(f"Duplicate notification registration: {entry.key}")
        result[entry.key] = entry
    return MappingProxyType(result)


_lock = Lock()
_manifest_snapshot = None
_registry = None


def registry() -> Registry:
    global _manifest_snapshot, _registry
    enabled = modules.current()
    with _lock:
        if _registry is None or _manifest_snapshot is not enabled:
            types = (*CORE_TYPES, *(item for manifest in enabled for item in manifest.notification_types))
            channels = (EMAIL, INBOX, *CHAT_CHANNELS, *(item for manifest in enabled for item in manifest.notification_channels))
            sections = (*CORE_SECTIONS, *(item for manifest in enabled for item in manifest.digest_sections))
            presets = (*CORE_PRESETS, *(item for manifest in enabled for item in manifest.notification_presets))
            _registry = Registry(_index(types), _index(channels), _index(sections), _index(presets))
            _manifest_snapshot = enabled
        return _registry


def settings_for(db):
    return db.info.get("notification_settings")


def render(db, draft: Draft) -> Message:
    settings = settings_for(db)
    configured = db.get(Setting, "public_base_url")
    base = (configured.value if configured else getattr(settings, "public_base_url", "")) or ""
    links = ()
    parts = urlsplit(base)
    if parts.scheme in {"http", "https"} and parts.netloc and draft.link_path.startswith("/") and not draft.link_path.startswith(("//", "/\\")):
        links = (base.rstrip("/") + draft.link_path,)
    lines = (*draft.facts, *links)
    subject = " ".join(draft.subject.replace("\r", " ").replace("\n", " ").split())[:200]
    html = "".join(f"<p>{escape(line)}</p>" for line in draft.facts)
    if links:
        html += f'<p><a href="{escape(links[0], quote=True)}">Open Logentra OS</a></p>'
    return Message(subject, "\n".join(lines), html, draft.facts, links[0] if links else "", draft.severity)


def configuration_secret(channel_type: NotificationChannel, config=None) -> str | None:
    name = (config or {}).get("secret_env")
    if isinstance(name, str) and SECRET_ENV.fullmatch(name):
        return os.environ.get(name) or None
    return next((value for name in channel_type.config_secret_env if (value := os.environ.get(name))), None)


@contextmanager
def _savepoint(db):
    connection = db.connection()
    # SQLite legacy transaction control can otherwise release an outermost
    # savepoint independently of the SQLAlchemy caller's transaction.
    if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN")
    with db.begin_nested():
        yield


def notify(db, type_key: str, draft: Draft) -> int:
    """Stage a non-event notification within the caller's transaction."""
    from .outbox import enqueue
    if type_key == DAILY_DIGEST.key or getattr(settings_for(db), "demo_mode", False):
        return 0
    try:
        with _savepoint(db):
            return enqueue(db, registry().types[type_key], draft)
    except Exception:
        log.warning("Notification could not be staged")
        return 0


def fanout(db, event: DomainEvent) -> None:
    if event.quiet or getattr(settings_for(db), "demo_mode", False):
        return
    from .outbox import enqueue

    for definition in registry().types.values():
        if not isinstance(event, definition.events):
            continue
        try:
            with _savepoint(db):
                draft = definition.build(db, event)
                if draft is not None:
                    enqueue(db, definition, draft)
        except Exception:
            log.warning("Notification event could not be staged")
