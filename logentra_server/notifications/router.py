"""HTTP configuration, history and own preferences."""

import time
from dataclasses import asdict, replace
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, or_
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from logentra_server import authz, service
from logentra_server.auth import Principal
from logentra_server.models import Role, User
from logentra_server.outbound_http import notification_policy
from logentra_server.pagination import clamp_page, count_rows, page_result
from logentra_server.schemas import ReplayIn
from logentra_server.utils import dumps, loads, uid

from . import configuration_secret, registry, render
from .chat import CHAT_CHANNELS
from .digest import TIME_KEY, TIME_PATTERN, digest_time, last_run
from .email import plausible_email
from .inbox import CHANNEL_ID, INBOX, InboxItem
from .models import Channel, Delivery, Preference, Rule
from .outbox import replay, send_notification, transport_error
from .types import DAILY_DIGEST, Draft

PREFIX = "/api/notifications"
TEST_INTERVAL = 15
BUILT_IN_CHANNEL_IDS = frozenset({CHANNEL_ID})


class ChannelChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(None, min_length=1, max_length=120, pattern=r"\S")
    kind: str | None = None
    enabled: bool | None = None
    config: dict | None = None
    secret: str | None = Field(None, max_length=4096)


class RuleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type_key: str | None = None
    channel_id: str | None = None
    audience: Literal["role", "user", "dynamic", "room"] | None = None
    target: str | None = None
    site_id: str | None = None
    area_id: str | None = None
    enabled: bool | None = None
    throttle_seconds: int | None = Field(None, ge=0, le=86400 * 30)
    mode: Literal["immediate", "digest"] | None = None


class PresetApply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channels: dict[str, str] = Field(default_factory=dict, max_length=50)
    site_id: str | None = Field(None, min_length=1)
    area_id: str | None = Field(None, min_length=1)
    dry_run: bool = False


class TestSend(BaseModel):
    address: str | None = Field(None, max_length=254)


class OwnPreferences(BaseModel):
    disabled: list[str] = Field(max_length=500)
    digest: list[str] | None = Field(None, max_length=500)


class DigestSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    time: str = Field(pattern=TIME_PATTERN)


class ReadInbox(BaseModel):
    ids: list[str] | None = Field(None, min_length=1, max_length=500)
    all: bool = False

    @model_validator(mode="after")
    def choose_items(self):
        if self.all == (self.ids is not None):
            raise ValueError("Choose item IDs or all items")
        return self


def _visible_inbox(db, principal):
    permitted = [key for key, item in registry().types.items() if principal.can(item.permission)]
    query = db.query(InboxItem).filter(InboxItem.user_id == principal.user_id,
                                       InboxItem.archived_at.is_(None), InboxItem.type_key.in_(permitted))
    return authz.scope_query(query, InboxItem, principal)


def _inbox_view(item):
    return {key: getattr(item, key) for key in
            ("id", "type_key", "severity", "title", "body", "link_path", "created_at", "read_at")}


def _get(db, model, identifier, label):
    result = db.get(model, identifier)
    if result is None:
        raise HTTPException(404, f"{label} not found")
    return result


def _audit(db, principal, action, kind, identifier, fields=()):
    service.audit(db, action, actor=principal.actor, user_id=principal.user_id,
                  entity_type=f"notification_{kind}", entity_id=identifier, detail={"fields": list(fields)})


def _scope(row):
    transport = registry().channels.get(row.kind)
    return transport.scope if transport else "user"


def _describe(row):
    transport = registry().channels.get(row.kind)
    if not transport or not transport.describe:
        return ""
    config = loads(row.config, {})
    return transport.describe(config, configuration_secret(transport, config) or row.secret)


def _channel_view(row):
    transport = registry().channels.get(row.kind)
    config = loads(row.config, {})
    managed = bool(transport and configuration_secret(transport, config))
    hidden = {field["key"] for field in transport.fields if field.get("write_only")} if transport else set()
    return {"id": row.id, "name": row.name, "kind": row.kind, "enabled": bool(row.enabled),
            "config": {key: value for key, value in config.items() if key not in hidden},
            "secret_managed": managed, "has_secret": bool(row.secret) or managed,
            "scope": _scope(row), "built_in": row.id in BUILT_IN_CHANNEL_IDS, "describe": _describe(row)}


def _catalogue_item(item):
    return {"key": item.key, "title": item.title, "fields": item.fields, "scope": item.scope,
            "secret_label": item.secret_label, "creatable": item.key != INBOX.key,
            "description": item.description}


def _type_view(item):
    return {"key": item.key, "title": item.title, "module": item.module, "permission": item.permission,
            "mandatory": item.mandatory, "throttle_seconds": item.throttle_seconds}


def _update_channel(row, body, settings):
    if body.kind and body.kind != row.kind:
        raise HTTPException(422, "Create a separate channel to change its kind")
    values = body.model_dump(exclude_none=True, exclude={"kind"})
    if not values.get("secret"):
        values.pop("secret", None)
    transport = registry().channels.get(row.kind)
    config = loads(row.config, {})
    try:
        if "config" in values:
            if transport is None:
                raise ValueError
            keys = {field["key"] for field in transport.fields}
            if set(values["config"]) - keys:
                raise ValueError
            validated = transport.validate({**config, **values["config"]})
            config = {key: value for key, value in validated.items() if key in keys}
            values["config"] = dumps(config)
        if transport and transport.validate_secret:
            managed = configuration_secret(transport, config)
            if transport in CHAT_CHANNELS:
                policy = notification_policy(settings)
                secret = values.get("secret", row.secret)
                webhook_url = transport.secret_label == "Webhook URL"
                if webhook_url and not (secret or managed or config.get("secret_env")):
                    raise HTTPException(422, "Enter the webhook URL or a secret environment variable")
                if "secret" in values:
                    transport.validate_secret(config, secret, policy=policy)
                if managed or ("config" in values and any(field.get("write_only") for field in transport.fields)):
                    transport.validate_secret(config, managed or secret, policy=policy)
            else:
                for secret in (values.get("secret"), managed):
                    if secret:
                        transport.validate_secret(config, secret)
    except ValueError:
        raise HTTPException(422, "Invalid notification channel settings") from None
    return _apply(row, values)


def _apply(row, values):
    changed = []
    for field, value in values.items():
        if getattr(row, field) != value:
            setattr(row, field, value)
            changed.append(field)
    return changed


RULE_FIELDS = tuple(RuleChange.model_fields)
DYNAMIC_TARGETS = ("assignee", "submitter", "escalation_role")


def _update_rule(db, row, body):
    values = body.model_dump(exclude_unset=True)
    for key in ("type_key", "channel_id", "audience", "target", "enabled", "mode"):
        if key in values and values[key] is None:
            raise HTTPException(422, f"{key} cannot be empty")
    current = {field: getattr(row, field) for field in RULE_FIELDS}
    current.update(values)
    if current["type_key"] not in ("*", *registry().types):
        raise HTTPException(422, "Unknown notification type")
    if current["type_key"] == DAILY_DIGEST.key and current["mode"] == "digest":
        raise HTTPException(422, "A daily summary cannot be held for a digest")
    if current["type_key"] == DAILY_DIGEST.key and current["audience"] == "dynamic":
        raise HTTPException(422, "Choose a valid audience")
    channel = db.get(Channel, current["channel_id"]) if current["channel_id"] else None
    if channel is None:
        raise HTTPException(422, "Choose a notification channel")
    audience, target = current["audience"], current["target"]
    if _scope(channel) == "room":
        valid = audience == "room" and target == "-"
    else:
        valid = bool(target) and (
            audience == "role" and db.get(Role, target) is not None
            or audience == "user" and db.get(User, target) is not None
            or audience == "dynamic" and target in DYNAMIC_TARGETS
        )
    if not valid:
        raise HTTPException(422, "Choose a valid audience")
    service.validate_location(db, current["site_id"], current["area_id"])
    return _apply(row, values)


PRESET_IDENTITY = ("type_key", "channel_id", "audience", "target", "site_id", "area_id")


def _rule_fields(row):
    return {**{field: getattr(row, field) for field in RULE_FIELDS}, "preset_key": row.preset_key}


def _rule_view(row):
    return {"id": row.id, **_rule_fields(row)}


def _preset(key):
    preset = registry().presets.get(key)
    if preset is None:
        raise HTTPException(404, "Notification preset not found")
    return preset


def _preset_channels(db, preset, body):
    if set(body.channels) != {slot.key for slot in preset.slots}:
        raise HTTPException(422, "Choose an eligible channel for every preset slot")
    needs_inbox = any(spec.slot == "inbox" for spec in preset.rules)
    ids = set(body.channels.values())
    if needs_inbox:
        ids.add(CHANNEL_ID)
    query = db.query(Channel).filter(Channel.id.in_(ids))
    if not body.dry_run:
        if db.get_bind().dialect.name == "sqlite":
            # Reserve SQLite's write lock before reading rules or location.
            query.update({Channel.enabled: Channel.enabled}, synchronize_session=False)
        else:
            # All apply requests lock the same channels in the same order.
            query = query.order_by(Channel.id).with_for_update()
    choices = {item.id: item for item in query if item.enabled}
    for slot in preset.slots:
        channel = choices.get(body.channels[slot.key])
        if channel is None or channel.kind not in slot.kinds or channel.kind not in registry().channels:
            raise HTTPException(422, "Choose an eligible channel for every preset slot")
    if needs_inbox and (CHANNEL_ID not in choices or choices[CHANNEL_ID].kind != INBOX.key):
        raise HTTPException(422, "The built-in inbox channel is unavailable")
    return {**body.channels, "inbox": CHANNEL_ID}


def _expand_preset(db, preset, body):
    channels = _preset_channels(db, preset, body)
    service.validate_location(db, body.site_id, body.area_id)
    role_names = {spec.target for spec in preset.rules if spec.audience == "role"}
    roles = dict(db.query(Role.name, Role.id).filter(Role.name.in_(role_names)).all())
    created, skipped = [], []
    planned = {}
    for spec in preset.rules:
        channel_id = channels[spec.slot]
        target = roles.get(spec.target) if spec.audience == "role" else spec.target
        details = {**asdict(spec), "channel_id": channel_id, "site_id": body.site_id, "area_id": body.area_id}
        if spec.type_key not in registry().types:
            skipped.append({**details, "reason": "Notification type unavailable"})
            continue
        if target is None:
            skipped.append({**details, "reason": "Role unavailable"})
            continue
        payload = RuleChange(type_key=spec.type_key, channel_id=channel_id, audience=spec.audience, target=target,
                             site_id=body.site_id, area_id=body.area_id, mode=spec.mode,
                             throttle_seconds=spec.throttle_seconds)
        row = Rule(enabled=1, mode="immediate", preset_key=preset.key)
        _update_rule(db, row, payload)
        identity = {field: getattr(row, field) for field in PRESET_IDENTITY}
        signature = tuple(identity.values())
        modes = {mode for mode, in db.query(Rule.mode).filter_by(**identity)}
        if signature in planned:
            modes.add(planned[signature])
        if modes:
            reason = "Already exists" if spec.mode in modes else "Already exists with a different delivery mode"
            skipped.append({**details, "reason": reason})
            continue
        planned[signature] = spec.mode
        created.append(_rule_fields(row))
        if not body.dry_run:
            row.id = uid("nrule")
            db.add(row)
    return {"created": created, "skipped": skipped}


def _audit_preset(db, principal, action, key, **counts):
    service.audit(db, action, actor=principal.actor, user_id=principal.user_id,
                  entity_type="notification_preset", entity_id=key, detail=counts)


def build_router(get_db, get_principal, settings):
    router = APIRouter(prefix=PREFIX, tags=["notifications"])

    def channel_admin(principal: Principal = Depends(get_principal)):
        principal.require("settings.manage")
        return principal

    def rule_admin(principal: Principal = Depends(get_principal)):
        principal.require("webhooks.manage")
        return principal

    def own_user(principal: Principal = Depends(get_principal)):
        if principal.mode != "user" or not principal.user_id:
            raise HTTPException(403, "A signed-in user is required")
        return principal

    @router.get("/types")
    def list_types(_principal=Depends(get_principal)):
        return [_type_view(item) for item in registry().types.values()]

    @router.get("/channels")
    def list_channels(db=Depends(get_db), _principal=Depends(channel_admin)):
        return {"items": [_channel_view(row) for row in db.query(Channel).order_by(Channel.name, Channel.id)],
                "catalogue": [_catalogue_item(item) for item in registry().channels.values()]}

    @router.post("/channels", status_code=201)
    def create_channel(body: ChannelChange, db=Depends(get_db), principal=Depends(channel_admin)):
        transport = registry().channels.get(body.kind)
        if transport and not _catalogue_item(transport)["creatable"]:
            raise HTTPException(409, "The built-in inbox channel already exists")
        if transport is None or body.name is None or body.config is None:
            raise HTTPException(422, "Channel kind, name and configuration are required")
        row = Channel(id=uid("nch"), kind=body.kind, enabled=1, config="{}", secret="")
        fields = _update_channel(row, body, settings)
        db.add(row)
        _audit(db, principal, "create", "channel", row.id, ["kind", *fields])
        db.commit()
        return _channel_view(row)

    @router.get("/channels/{cid}")
    def get_channel(cid: str, db=Depends(get_db), _principal=Depends(channel_admin)):
        return _channel_view(_get(db, Channel, cid, "Channel"))

    @router.patch("/channels/{cid}")
    def patch_channel(cid: str, body: ChannelChange, db=Depends(get_db), principal=Depends(channel_admin)):
        row = _get(db, Channel, cid, "Channel")
        if cid in BUILT_IN_CHANNEL_IDS and (body.enabled is False or body.kind not in (None, INBOX.key)):
            raise HTTPException(409, "The built-in inbox channel cannot be disabled or changed to another kind")
        fields = _update_channel(row, body, settings)
        if fields:
            _audit(db, principal, "update", "channel", cid, fields)
        db.commit()
        return _channel_view(row)

    @router.delete("/channels/{cid}")
    def delete_channel(cid: str, db=Depends(get_db), principal=Depends(channel_admin)):
        row = _get(db, Channel, cid, "Channel")
        if cid in BUILT_IN_CHANNEL_IDS:
            raise HTTPException(409, "The built-in inbox channel cannot be deleted")
        if db.query(Rule.id).filter_by(channel_id=cid).first():
            raise HTTPException(409, "Remove rules using this channel first")
        db.delete(row)
        _audit(db, principal, "delete", "channel", cid)
        db.commit()
        return {"ok": True}

    @router.post("/channels/{cid}/test")
    def test_channel(cid: str, body: TestSend, db=Depends(get_db), principal=Depends(channel_admin)):
        row = _get(db, Channel, cid, "Channel")
        if settings.demo_mode:
            raise HTTPException(409, "Notifications are disabled in demo mode")
        transport = registry().channels.get(row.kind)
        if transport is None or not row.enabled:
            raise HTTPException(409, "Enable a configured channel before testing")
        if transport.inline is not None:
            raise HTTPException(409, "Test sends require an external notification channel")
        if transport.scope == "room":
            if "address" in body.model_fields_set:
                raise HTTPException(422, "Test sends to a room do not take an address")
            target = f"room:{cid}"
        else:
            user = db.get(User, principal.user_id) if principal.user_id else None
            target = plausible_email(body.address) if body.address is not None else transport.destination(user) if user else None
            if not target:
                raise HTTPException(422, "Enter a valid test email or add one to your user account")
        now = time.time()
        claimed = db.query(Channel).filter(Channel.id == cid, Channel.enabled == 1,
                                           or_(Channel.last_test_at.is_(None), Channel.last_test_at <= now - TEST_INTERVAL)
                                           ).update({"last_test_at": now}, synchronize_session=False)
        if not claimed:
            raise HTTPException(429, "Wait before sending another test through this channel",
                                headers={"Retry-After": str(TEST_INTERVAL)})
        config = loads(row.config, {})
        secret = configuration_secret(transport, config) or row.secret
        message = render(db, Draft("Logentra OS notification test", ("Your notification channel is configured.",), ""))
        if transport.scope == "room":
            message = replace(message, delivery_id=uid("ntest"), type_key="notification.test", created_at=now)
        _audit(db, principal, "test", "channel", cid)
        db.commit()
        try:
            send_notification(transport, config, secret, target, message, settings)
        except Exception as exc:
            raise HTTPException(502, (transport.classify or transport_error)(exc)[1]) from None
        return {"ok": True}

    @router.get("/presets")
    def list_presets(db=Depends(get_db), _principal=Depends(rule_admin)):
        counts = dict(db.query(Rule.preset_key, func.count()).filter(Rule.preset_key.is_not(None))
                      .group_by(Rule.preset_key))
        channels = db.query(Channel).filter_by(enabled=1).order_by(Channel.name, Channel.id).all()
        return [
            {"key": preset.key, "title": preset.title, "description": preset.description, "module": preset.module,
             "rule_count": counts.get(preset.key, 0),
             "slots": [
                 {**asdict(slot), "channels": [{"id": item.id, "name": item.name, "kind": item.kind}
                                               for item in channels if item.kind in slot.kinds
                                               and item.kind in registry().channels]}
                 for slot in preset.slots
             ]}
            for preset in registry().presets.values()
        ]

    @router.post("/presets/{key}/apply")
    def apply_preset(key: str, body: PresetApply, db=Depends(get_db), principal=Depends(rule_admin)):
        result = _expand_preset(db, _preset(key), body)
        if not body.dry_run:
            _audit_preset(db, principal, "apply", key, created=len(result["created"]), skipped=len(result["skipped"]))
            db.commit()
        return result

    @router.delete("/presets/{key}/rules")
    def remove_preset(key: str, db=Depends(get_db), principal=Depends(rule_admin)):
        removed = db.query(Rule).filter_by(preset_key=key).delete(synchronize_session=False)
        if not removed:
            _preset(key)
        _audit_preset(db, principal, "remove", key, removed=removed)
        db.commit()
        return {"removed": removed}

    @router.get("/rules")
    def list_rules(page: int = 1, page_size: int = 20, db=Depends(get_db), _principal=Depends(rule_admin)):
        page, page_size = clamp_page(page, page_size)
        query = db.query(Rule).order_by(Rule.id)
        rows = query.offset((page - 1) * page_size).limit(page_size)
        return {
            **page_result([_rule_view(row) for row in rows],
                          count_rows(query, Rule.id), page, page_size),
            "channels": [{"id": row.id, "name": row.name, "scope": _scope(row)} for row in db.query(Channel).order_by(Channel.name)],
            "roles": [{"id": row.id, "name": row.name} for row in db.query(Role).order_by(Role.name)],
            "users": [{"id": row.id, "name": row.username} for row in db.query(User).order_by(User.username)],
        }

    @router.post("/rules", status_code=201)
    def create_rule(body: RuleChange, db=Depends(get_db), principal=Depends(rule_admin)):
        row = Rule(id=uid("nrule"), enabled=1, mode="immediate")
        fields = _update_rule(db, row, body)
        db.add(row)
        _audit(db, principal, "create", "rule", row.id, fields)
        db.commit()
        return _rule_view(row)

    @router.get("/rules/{rid}")
    def get_rule(rid: str, db=Depends(get_db), _principal=Depends(rule_admin)):
        row = _get(db, Rule, rid, "Rule")
        return _rule_view(row)

    @router.patch("/rules/{rid}")
    def patch_rule(rid: str, body: RuleChange, db=Depends(get_db), principal=Depends(rule_admin)):
        row = _get(db, Rule, rid, "Rule")
        fields = _update_rule(db, row, body)
        if fields:
            _audit(db, principal, "update", "rule", rid, fields)
        db.commit()
        return _rule_view(row)

    @router.delete("/rules/{rid}")
    def delete_rule(rid: str, db=Depends(get_db), principal=Depends(rule_admin)):
        db.delete(_get(db, Rule, rid, "Rule"))
        _audit(db, principal, "delete", "rule", rid)
        db.commit()
        return {"ok": True}

    @router.get("/deliveries")
    def list_deliveries(db=Depends(get_db), principal=Depends(rule_admin), page: int = 1, page_size: int = 20,
                        type_key: str | None = None, state: str | None = None,
                        channel_id: str | None = None, user_id: str | None = None):
        page, page_size = clamp_page(page, page_size)
        query = db.query(Delivery, Channel).outerjoin(Channel, Delivery.channel_id == Channel.id)
        for field, value in ((Delivery.type_key, type_key), (Delivery.state, state),
                             (Delivery.channel_id, channel_id), (Delivery.user_id, user_id)):
            if value is not None:
                query = query.filter(field == value)
        rows = query.order_by(Delivery.created_at.desc(), Delivery.id.desc()).offset((page - 1) * page_size).limit(page_size)
        items = [{"id": row.id, "channel_id": row.channel_id, "user_id": row.user_id, "type_key": row.type_key,
                  **({"target": row.target} if principal.can("users.manage") else {}), "subject": row.subject, "state": row.state, "error": row.error,
                  "attempts": row.attempts, "suppressed_count": row.suppressed_count, "replays": row.replays,
                  "created_at": row.created_at,
                  **({"channel_name": channel.name, "describe": _describe(channel)}
                     if row.meta is not None and channel is not None else {}),
                  "can_replay": bool(channel and channel.enabled and row.state == "dead" and row.replays < 3)}
                 for row, channel in rows]
        return page_result(items, count_rows(query, Delivery.id), page, page_size)

    @router.post("/deliveries/{did}/replay", status_code=202)
    def replay_delivery(did: str, body: ReplayIn, db=Depends(get_db), principal=Depends(rule_admin)):
        _get(db, Delivery, did, "Delivery")
        if settings.demo_mode or not replay(db, did):
            raise HTTPException(409, "Delivery is not eligible for replay")
        _audit(db, principal, "replay", "delivery", did, ("reason", "state"))
        db.commit()
        return {"id": did, "state": "pending"}

    @router.get("/inbox")
    def list_inbox(state: Literal["unread", "all"] = "all", page: int = 1, page_size: int = 20,
                   type_key: str | None = None, db=Depends(get_db), principal=Depends(own_user)):
        visible = _visible_inbox(db, principal)
        unread = visible.filter(InboxItem.read_at.is_(None))
        query = unread if state == "unread" else visible
        if type_key is not None:
            query = query.filter(InboxItem.type_key == type_key)
        page, page_size = clamp_page(page, page_size)
        items = query.order_by(InboxItem.created_at.desc(), InboxItem.id.desc()).offset(
            (page - 1) * page_size,
        ).limit(page_size)
        return {**page_result([_inbox_view(item) for item in items], count_rows(query, InboxItem.id), page, page_size),
                "unread_count": count_rows(unread, InboxItem.id)}

    @router.get("/inbox/unread-count")
    def inbox_count(db=Depends(get_db), principal=Depends(own_user)):
        unread = _visible_inbox(db, principal).filter(InboxItem.read_at.is_(None))
        return {"unread_count": count_rows(unread, InboxItem.id)}

    @router.post("/inbox/read")
    def read_inbox(body: ReadInbox, db=Depends(get_db), principal=Depends(own_user)):
        query = _visible_inbox(db, principal).filter(InboxItem.read_at.is_(None))
        if body.ids is not None:
            query = query.filter(InboxItem.id.in_(body.ids))
        updated = query.update({InboxItem.read_at: time.time()}, synchronize_session=False)
        db.commit()
        return {"updated": updated}

    def change_inbox_item(db, principal, iid, changes):
        query = _visible_inbox(db, principal).filter(InboxItem.id == iid)
        if not query.update(changes, synchronize_session=False):
            raise HTTPException(404, "Inbox item not found")
        db.commit()
        return {"ok": True}

    @router.post("/inbox/{iid}/read")
    def read_inbox_item(iid: str, db=Depends(get_db), principal=Depends(own_user)):
        return change_inbox_item(db, principal, iid, {InboxItem.read_at: func.coalesce(InboxItem.read_at, time.time())})

    @router.post("/inbox/{iid}/unread")
    def unread_inbox_item(iid: str, db=Depends(get_db), principal=Depends(own_user)):
        return change_inbox_item(db, principal, iid, {InboxItem.read_at: None})

    @router.delete("/inbox/{iid}")
    def archive_inbox_item(iid: str, db=Depends(get_db), principal=Depends(own_user)):
        return change_inbox_item(db, principal, iid, {InboxItem.archived_at: time.time()})

    @router.get("/digest")
    def get_digest_settings(db=Depends(get_db), _principal=Depends(channel_admin)):
        return {"time": digest_time(db), "last_run": last_run(db)}

    @router.put("/digest")
    def put_digest_settings(body: DigestSettings, db=Depends(get_db), principal=Depends(channel_admin)):
        if body.time != digest_time(db):
            service.set_setting(db, TIME_KEY, body.time)
            _audit(db, principal, "update", "digest", TIME_KEY, ("time",))
            db.commit()
        return {"time": digest_time(db), "last_run": last_run(db)}

    def prefs(db, principal):
        choices = {row.type_key: (bool(row.disabled), row.mode == "digest")
                   for row in db.query(Preference).filter_by(user_id=principal.user_id)}
        return [{**_type_view(item), "disabled": not item.mandatory and choices.get(item.key, (False, False))[0],
                 "digest": not item.mandatory and choices.get(item.key, (False, False))[1]}
                for item in registry().types.values() if principal.can(item.permission)]

    @router.get("/prefs")
    def get_prefs(db=Depends(get_db), principal=Depends(own_user)):
        return prefs(db, principal)

    @router.put("/prefs")
    def update_prefs(body: OwnPreferences, db=Depends(get_db), principal=Depends(own_user)):
        available = {item["key"]: item for item in prefs(db, principal)}
        if set(body.disabled) - available.keys():
            raise HTTPException(422, "Unknown or unavailable notification type")
        if body.digest is not None and set(body.digest) - {
            key for key, item in available.items() if not item["mandatory"] and key != DAILY_DIGEST.key
        }:
            raise HTTPException(422, "Unknown or unavailable digest notification type")
        insert = postgres_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
        changed = False
        for key, item in sorted(available.items()):
            if item["mandatory"]:
                continue
            disabled = int(key in body.disabled)
            values = {"disabled": disabled}
            different = Preference.disabled != disabled
            if body.digest is not None:
                mode = "digest" if key in body.digest else None
                values["mode"] = mode
                different = or_(different, Preference.mode.is_distinct_from(mode))
            statement = insert(Preference).values(user_id=principal.user_id, type_key=key, **values)
            result = db.execute(statement.on_conflict_do_update(
                index_elements=[Preference.user_id, Preference.type_key],
                set_=values, where=different,
            ))
            changed |= bool(result.rowcount)
        if changed:
            _audit(db, principal, "update", "preferences", principal.user_id, ("disabled",) if body.digest is None else ("disabled", "digest"))
        db.commit()
        return prefs(db, principal)

    return router
