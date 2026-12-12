"""Compile due notification facts and scoped snapshots in the existing worker."""

import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import Float, cast
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from logentra_server import authz, sitetime
from logentra_server.auth import principal_from_user
from logentra_server.models import Setting, Site, User
from logentra_server.utils import loads, uid, utcnow_iso

from . import registry, render, settings_for
from .models import Channel, Delivery, Rule
from .types import DAILY_DIGEST, Draft, _label

TIME_KEY = "notifications.digest_time"
LAST_RUN_KEY = "notifications.digest_last_run"
TIME_PATTERN = r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"
SEVERITY = {"critical": 4, "error": 3, "warning": 2, "info": 1}
log = logging.getLogger(__name__)
ITEM_LIMIT = 100
FACT_LIMIT = 5


@dataclass(frozen=True, slots=True)
class Recipient:
    user: User | None
    site_id: str | None
    area_id: str | None

    def scope(self, query, model):
        return authz.scope_query(query, model, self)


def digest_time(db):
    setting = db.get(Setting, TIME_KEY)
    return setting.value if setting and re.fullmatch(TIME_PATTERN, setting.value or "") else "07:00"


def last_run(db):
    setting = db.get(Setting, LAST_RUN_KEY)
    return float(setting.value) if setting and setting.value else None


def _wall_epoch(day, clock, zone):
    utc = sitetime.local_to_utc_text(day.isoformat(), clock, zone)
    return datetime.fromisoformat(utc).replace(tzinfo=timezone.utc).timestamp()


def slot_for(db, site_id, now, *, next_slot=True):
    zone = sitetime.zone_for_site(db, site_id)
    day = datetime.fromtimestamp(now, zone).date()
    clock = digest_time(db)
    slot = _wall_epoch(day, clock, zone)
    if next_slot and slot <= now:
        return _wall_epoch(day + timedelta(days=1), clock, zone)
    return slot


def metadata(message):
    return json.dumps({"facts": message.facts, "link": message.link, "severity": message.severity},
                      separators=(",", ":"))


def _held(db, now):
    return db.query(Delivery).filter(Delivery.state == "held", Delivery.digest_slot <= now)


def _subscriptions(db):
    from .outbox import _recipients

    rules = db.query(Rule).filter_by(type_key=DAILY_DIGEST.key, enabled=1, mode="immediate")
    for rule in rules:
        if rule.audience == "room":
            yield (rule.channel_id, None, rule.id, True), rule.id
        elif rule.audience in ("role", "user"):
            for user in _recipients(db, rule, Draft("", (), "")):
                if authz.allows_location(rule, user.site_id, user.area_id):
                    yield (rule.channel_id, user.id, None, False), rule.id


def _group_facts(items):
    groups = defaultdict(list)
    ranked = sorted(items, key=lambda row: (
        -SEVERITY.get(loads(row.meta, {}).get("severity"), 0), row.created_at, row.id,
    ))
    for row in ranked[:ITEM_LIMIT]:
        groups[row.type_key].append(row)
    facts = []
    counts = Counter(row.type_key for row in ranked)
    for key, rows in groups.items():
        title = _label(registry().types[key].title)
        count = counts[key]
        lines = [_label(line) for row in rows for line in loads(row.meta, {}).get("facts", ())]
        facts.extend((f"{title} ({count})", *lines[:FACT_LIMIT]))
        omitted = max(0, len(lines) - FACT_LIMIT) + count - len(rows)
        if omitted:
            facts.append(f"and {omitted} more")
    if len(ranked) > ITEM_LIMIT:
        facts.append(f"Showing details for up to {ITEM_LIMIT} of {len(ranked)} updates")
    return facts, loads(ranked[0].meta, {}).get("severity", "info") if ranked else "info"


def _compile(db, group, subscription_ids, now):
    from .outbox import allowed, opted_out

    channel_id, user_id, room_rule_id, room = group
    # Serialize the snapshot-only case too, for which there are no held rows to lock.
    db.query(Channel).filter(Channel.id == channel_id).update({Channel.enabled: Channel.enabled})
    channel = db.get(Channel, channel_id) if channel_id else None
    user = db.get(User, user_id) if user_id else None
    rule = db.get(Rule, room_rule_id) if room_rule_id else None
    source = rule if room else user
    transport = registry().channels.get(channel.kind) if channel and channel.enabled else None
    query = _held(db, now).filter(Delivery.channel_id == channel_id, Delivery.user_id == user_id)
    if room:
        query = query.filter(Delivery.rule_id == room_rule_id, Delivery.target.like("room:%"))
    else:
        query = query.filter(Delivery.target.not_like("room:%"))
    if user is not None and not user.is_active:
        return bool(query.update({"state": "skipped", "finished_at": now, "error": "Recipient is inactive"},
                                 synchronize_session=False))
    if user and not allowed(user, DAILY_DIGEST, user.site_id, user.area_id):
        return False

    claim = uid("digest")
    claimed = query.update({"state": "digesting", "claim_token": claim}, synchronize_session=False)
    claimed_rows = db.query(Delivery).filter_by(state="digesting", claim_token=claim)
    items = claimed_rows.all() if claimed else []
    if claimed:
        claimed_rows.update({"state": "digested", "finished_at": now, "claim_token": None},
                            synchronize_session=False)
    if not source or not transport or transport.scope != ("room" if room else "user"):
        return bool(claimed)
    recipient = Recipient(user, source.site_id, source.area_id)
    if room:
        if not rule.enabled or rule.channel_id != channel_id or rule.audience != "room":
            return bool(claimed)

    def visible(row):
        definition = registry().types.get(row.type_key)
        if not definition:
            return False
        if room:
            return authz.allows_location(recipient, row.site_id, row.area_id)
        return allowed(user, definition, row.site_id, row.area_id) and not opted_out(db, user_id, definition)

    visible_items = [row for row in items if visible(row)]
    today_slot = slot_for(db, recipient.site_id, now, next_slot=False) if subscription_ids else None
    subscribed = today_slot is not None and today_slot <= now and (
        room or not opted_out(db, user_id, DAILY_DIGEST)
    ) and any(
        room or (authz.allows_location(candidate, user.site_id, user.area_id) and (
            (candidate.audience == "user" and candidate.target == user.id)
            or (candidate.audience == "role" and candidate.target == user.role_id)
        ))
        for candidate in db.query(Rule).filter(Rule.id.in_(subscription_ids), Rule.enabled == 1,
                                               Rule.channel_id == channel_id, Rule.type_key == DAILY_DIGEST.key)
    )
    if not visible_items and not subscribed:
        return bool(claimed)

    # Coalesce missed held slots into a single catch-up, keyed by the most recent slot.
    slot = max((row.digest_slot for row in items), default=0.0)
    if subscribed:
        slot = max(slot, today_slot)
    key = f"digest:{room_rule_id if room else user_id}:{channel_id}:{slot}"
    if db.query(Delivery.id).filter_by(type_key=DAILY_DIGEST.key, dedupe_key=key).first():
        return bool(claimed)
    zone = sitetime.zone_for_site(db, recipient.site_id)
    day = datetime.fromtimestamp(now, zone).date()
    today = _wall_epoch(day, "00:00", zone)
    sent_today = db.query(Delivery.id).filter_by(
        channel_id=channel_id, user_id=user_id, rule_id=room_rule_id, type_key=DAILY_DIGEST.key,
    ).filter(Delivery.created_at >= today).first()
    if sent_today:
        if visible_items:
            tomorrow = _wall_epoch(day + timedelta(days=1), digest_time(db), zone)
            db.query(Delivery).filter(Delivery.id.in_([item.id for item in visible_items])).update(
                {"state": "held", "finished_at": None, "digest_slot": tomorrow}, synchronize_session=False,
            )
        return bool(claimed)
    facts, severity = _group_facts(visible_items)
    principal = principal_from_user(user) if user else None
    for section in registry().sections.values():
        if room or (principal and principal.can(section.permission)):
            try:
                with db.begin_nested():
                    lines = section.build(db, recipient, now)
            except Exception:
                log.warning("Notification digest section could not be built")
                continue
            if lines:
                facts.extend((_label(section.title), *(_label(line) for line in lines)))
    if not facts:
        return bool(claimed)

    site = db.get(Site, recipient.site_id) if recipient.site_id else None
    name = _label(site.name) if site else "Logentra OS"
    count = len(visible_items)
    subject = f"{name} daily summary"
    if count:
        subject += f": {count} " + ("update" if count == 1 else "updates")
    draft = Draft(subject, tuple(facts), key,
                  severity=severity, site_id=recipient.site_id, area_id=recipient.area_id)
    message = render(db, draft)
    target = f"room:{channel_id}" if room else transport.destination(user)
    state = "delivered" if transport.inline and target and not room else "pending" if target else "skipped"
    delivery = Delivery(id=uid("ntf"), rule_id=room_rule_id, channel_id=channel_id, user_id=user_id,
                        site_id=draft.site_id, area_id=draft.area_id, type_key=DAILY_DIGEST.key,
                        target=target or "", subject=message.subject, body=message.body, html=message.html,
                        meta=metadata(message) if room else None, dedupe_key=key, state=state, created_at=now,
                        digest_slot=slot, available_at=now if state == "pending" else None,
                        finished_at=None if state == "pending" else now,
                        error=None if target else transport.missing_target)
    if state == "delivered":
        transport.inline(db, delivery, user, draft, message)
    db.add(delivery)
    return True


def tick(session_factory, now):
    with session_factory() as db:
        if getattr(settings_for(db), "demo_mode", False):
            return 0
        groups = defaultdict(list)
        due = _held(db, now).with_entities(
            Delivery.channel_id, Delivery.user_id, Delivery.rule_id, Delivery.target,
        ).distinct()
        for channel_id, user_id, rule_id, target in due:
            room = target.startswith("room:")
            groups[(channel_id, None if room else user_id, rule_id if room else None, room)]
        for group, rule_id in _subscriptions(db):
            groups[group].append(rule_id)
    processed = 0
    for group, subscription_ids in groups.items():
        with session_factory.begin() as db:
            if _compile(db, group, subscription_ids, now):
                insert = postgres_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
                stamp = utcnow_iso()
                db.execute(insert(Setting).values(key=LAST_RUN_KEY, value=str(now), updated_at=stamp)
                           .on_conflict_do_update(index_elements=[Setting.key],
                                                  set_={"value": str(now), "updated_at": stamp},
                                                  where=cast(Setting.value, Float) <= now))
                processed += 1
    return processed
