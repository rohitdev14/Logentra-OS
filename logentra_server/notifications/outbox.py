"""Recipient resolution and durable delivery state transitions."""

import logging
import smtplib
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from logentra_server import authz
from logentra_server.auth import principal_from_user
from logentra_server.models import Role, User
from logentra_server.utils import loads, uid

from . import configuration_secret, registry, render
from .inbox import InboxItem
from .models import Channel, Delivery, Preference, Rule
from .types import Draft, Message, NotificationType

log = logging.getLogger(__name__)
DAY = 86400


def allowed(user, definition, site_id, area_id):
    if user is None or not user.is_active:
        return False
    principal = principal_from_user(user)
    return principal.can(definition.permission) and authz.allows_location(principal, site_id, area_id)


def opted_out(db, user_id, definition):
    if definition.mandatory:
        return False
    pref = db.get(Preference, (user_id, definition.key))
    return bool(pref and pref.disabled)


def _recipients(db, rule, draft):
    users = db.query(User).options(selectinload(User.role)).filter(User.is_active == 1)
    if rule.audience == "role":
        return users.filter(User.role_id == rule.target)
    if rule.audience == "user":
        return users.filter(User.id == rule.target)
    if rule.target == "escalation_role":
        return users.join(Role).filter(Role.name == draft.escalation_role) if draft.escalation_role else ()
    target = getattr(draft, rule.target, None)
    return users.filter(User.id == target) if target else ()


def enqueue(db, definition: NotificationType, draft: Draft) -> int:
    rules = (db.query(Rule).filter(Rule.enabled == 1, Rule.type_key.in_(("*", definition.key)),
                                  or_(Rule.site_id.is_(None), Rule.site_id == draft.site_id),
                                  or_(Rule.area_id.is_(None), Rule.area_id == draft.area_id))
             .order_by(Rule.id).with_for_update())
    selected = list(rules)
    if not selected:
        return 0
    if db.get_bind().dialect.name == "sqlite":
        # Take the write lock before consulting the throttle window.
        db.execute(update(Rule).where(Rule.id.in_([rule.id for rule in selected])).values(enabled=Rule.enabled))
    now = time.time()
    message = render(db, draft)
    count = 0
    for rule in selected:
        channel = db.get(Channel, rule.channel_id)
        transport = registry().channels.get(channel.kind) if channel and channel.enabled else None
        if transport is None:
            continue
        throttle = definition.throttle_seconds if rule.throttle_seconds is None else rule.throttle_seconds
        for user in _recipients(db, rule, draft):
            if not allowed(user, definition, draft.site_id, draft.area_id) or opted_out(db, user.id, definition):
                continue
            delivery_draft, delivery_message = draft, message
            if (throttle or definition.key == "out_of_range") and draft.dedupe_key:
                history = db.query(Delivery).filter_by(rule_id=rule.id, user_id=user.id, type_key=definition.key,
                                                       dedupe_key=draft.dedupe_key)
                if definition.key != "out_of_range":
                    history = history.filter(Delivery.created_at >= now - throttle)
                prior = history.order_by(Delivery.created_at.desc(), Delivery.id.desc()).first()
                if prior is not None:
                    if throttle and prior.created_at >= now - throttle:
                        prior.suppressed_count += 1
                        continue
                    if definition.key == "out_of_range" and prior.suppressed_count:
                        since = datetime.fromtimestamp(prior.created_at, timezone.utc).strftime("%H:%M")
                        summary = f"{prior.suppressed_count} similar since {since} UTC"
                        delivery_draft = replace(draft, facts=(*draft.facts, summary))
                        delivery_message = render(db, delivery_draft)
            target = transport.destination(user)
            delivery = Delivery(
                id=uid("ntf"), rule_id=rule.id, channel_id=channel.id, user_id=user.id,
                site_id=draft.site_id, area_id=draft.area_id, type_key=definition.key,
                target=target or "", subject=delivery_message.subject, body=delivery_message.body, html=delivery_message.html,
                dedupe_key=draft.dedupe_key, created_at=now,
                available_at=now if target else None, finished_at=None if target else now,
                state="pending" if target else "skipped", error=None if target else transport.missing_target,
            )
            if transport.inline is not None:
                delivery.state, delivery.available_at, delivery.finished_at = "delivered", None, now
                delivery.error = None
                transport.inline(db, delivery, user, delivery_draft, delivery_message)
            db.add(delivery)
            count += 1
    return count


def replay(db, delivery_id: str) -> bool:
    enabled = db.query(Channel.id).filter(Channel.enabled == 1)
    return bool(db.query(Delivery).filter(
        Delivery.id == delivery_id, Delivery.state == "dead", Delivery.replays < 3,
        Delivery.channel_id.in_(enabled.statement),
    ).update({
        "state": "pending", "attempts": 0, "replays": Delivery.replays + 1, "available_at": time.time(),
        "claim_token": None, "finished_at": None, "error": None,
    }, synchronize_session=False))


def purge(db, now: float) -> None:
    db.query(Delivery).filter(or_(
        and_(Delivery.state == "delivered", Delivery.finished_at < now - 30 * DAY),
        and_(Delivery.state.in_(("dead", "skipped")), Delivery.finished_at < now - 90 * DAY),
    )).delete(synchronize_session=False)

    db.query(InboxItem).filter(or_(
        InboxItem.archived_at.is_not(None),
        InboxItem.created_at < now - 90 * DAY,
        and_(InboxItem.read_at.is_not(None), InboxItem.created_at < now - 30 * DAY),
    )).delete(synchronize_session=False)
    ranked = select(
        InboxItem.id, func.row_number().over(
            partition_by=InboxItem.user_id, order_by=(InboxItem.created_at.desc(), InboxItem.id.desc()),
        ).label("position"),
    ).subquery()
    db.query(InboxItem).filter(InboxItem.id.in_(select(ranked.c.id).where(ranked.c.position > 500))).delete(
        synchronize_session=False,
    )


def transport_error(exc):
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        codes = [code for code, _message in exc.recipients.values()]
        return any(400 <= code < 500 for code in codes), "SMTP rejected the recipient"
    if isinstance(exc, smtplib.SMTPResponseException):
        return 400 <= exc.smtp_code < 500, f"SMTP returned status {exc.smtp_code}"
    if isinstance(exc, (OSError, smtplib.SMTPServerDisconnected)):
        return True, "Connection to the notification provider failed"
    return False, "Notification provider could not send the message"


def dispatch_one(session_factory, settings) -> bool:
    if settings.demo_mode:
        return False
    now = time.time()
    token = uid("nclaim")
    with session_factory.begin() as db:
        due = (Delivery.state.in_(("pending", "sending")), Delivery.available_at <= now)
        row = db.query(Delivery).filter(*due).order_by(Delivery.available_at, Delivery.id).first()
        if row is None:
            return False
        claimed = db.query(Delivery).filter(Delivery.id == row.id, *due).update(
            {"state": "sending", "claim_token": token, "available_at": now + 180}, synchronize_session=False,
        )
        if not claimed:
            return True
        identifier, attempt = row.id, row.attempts + 1
        channel = db.get(Channel, row.channel_id) if row.channel_id else None
        transport = registry().channels.get(channel.kind) if channel and channel.enabled else None
        definition = registry().types.get(row.type_key)
        user = db.get(User, row.user_id) if row.user_id else None
        eligible = (definition and allowed(user, definition, row.site_id, row.area_id)
                    and not opted_out(db, row.user_id, definition))
        invalid_transport = False
        try:
            target = transport.destination(user) if transport and eligible else None
        except Exception:
            invalid_transport = True
            target = None
        if transport and target == row.target and target:
            config = loads(channel.config, {})
            secret = configuration_secret(transport) or channel.secret
            message = Message(row.subject, row.body, row.html)
        else:
            transport = None

    retry, error = False, None
    state = "delivered"
    if invalid_transport:
        state, error = "dead", "Notification destination could not be resolved"
    elif transport is None:
        state, error = "skipped", "Channel or recipient is no longer eligible"
    else:
        try:
            transport.send(config, secret, target, message)
        except Exception as exc:
            retryable, error = transport_error(exc)
            retry = retryable and attempt < settings.webhook_attempts
            state = "pending" if retry else "dead"
    now = time.time()
    with session_factory.begin() as db:
        db.query(Delivery).filter_by(id=identifier, claim_token=token).update({
            "state": state, "attempts": attempt, "error": error, "claim_token": None,
            "available_at": now + min(3600, settings.webhook_backoff_seconds * 2 ** (attempt - 1)) if retry else None,
            "finished_at": None if retry else now,
        }, synchronize_session=False)
    return True


class NotificationWorker:
    def __init__(self, session_factory, settings):
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.run, args=(session_factory, settings),
                                       name="logentra-notifications", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.thread.join(timeout=12)

    def run(self, session_factory, settings):
        if settings.demo_mode:
            return
        next_purge = 0.0
        while not self.stop_event.is_set():
            try:
                now = time.time()
                if now >= next_purge:
                    with session_factory.begin() as db:
                        purge(db, now)
                    next_purge = now + 3600
                if dispatch_one(session_factory, settings):
                    continue
            except SQLAlchemyError:
                log.warning("Notification queue database operation failed")
            self.stop_event.wait(0.5)
