import json
import re
import socket
from dataclasses import replace

import httpx
import pytest
from sqlalchemy import inspect, text

from logentra_server.bus import get_bus
from logentra_server.domain_events import WorkOrderCreated
from logentra_server.models import AuditLog, WorkOrder
from logentra_server.notifications import Message, configuration_secret, notify, registry, render
from logentra_server.notifications import outbox
from logentra_server.notifications.chat import (
    GOOGLE_CHAT, SLACK, TEAMS, WEBHOOK, _body, google_payload, slack_payload, teams_payload, webhook_payload,
)
from logentra_server.notifications.models import Channel, Delivery
from logentra_server.outbound_http import NetPolicy, OutboundError, sign_payload

from test_notifications import BASE, channel, database_url as database_url, notices as notices, rows, rule, user


RELAY = "https://relay.northbrook.example/northbrook-placeholder"
SLACK_URL = "https://hooks.slack.com/<your-webhook-path>"
ROOM_CLOCK = 5000.0


@pytest.fixture(autouse=True)
def network(monkeypatch):
    requests = []
    answers = []

    getaddrinfo = socket.getaddrinfo

    def no_dns(host, *args, **kwargs):
        if host not in ("localhost", "127.0.0.1", "::1"):
            pytest.fail("Unexpected provider DNS lookup")
        return getaddrinfo(host, *args, **kwargs)

    def send(request):
        requests.append(request)
        answer = answers.pop(0) if answers else 204
        if isinstance(answer, Exception):
            raise answer
        status, headers = answer if isinstance(answer, tuple) else (answer, {})
        return httpx.Response(status, headers=headers, content=b"private provider response")

    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_: httpx.MockTransport(send))
    monkeypatch.setattr(outbox, "_room_last_send", {})
    return requests, answers


def public_dns(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: [
        (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("1.1.1.1", 443)),
    ])


@pytest.mark.parametrize("transport,url,valid", [
    (SLACK, SLACK_URL, True),
    (SLACK, "https://HOOKS.SLACK.COM/<your-webhook-path>", True),
    (SLACK, "https://hooks.slack.com.northbrook.example/x", False),
    (SLACK, "https://evilhooks.slack.com/x", False),
    (SLACK, "https://hooks.slack.com./x", False),
    (SLACK, "https://hooks.slack.com:8443/x", False),
    (SLACK, "https://hooks.slack.com/x#", False),
    (SLACK, "https://1.1.1.1/x", False),
    (SLACK, "https://placeholder@hooks.slack.com/x", False),
    (TEAMS, "https://northbrook.logic.azure.com/<your-workflow-path>", True),
    (TEAMS, "https://northbrook.powerplatform.com/<your-workflow-path>", True),
    (TEAMS, "https://logic.azure.com/<your-workflow-path>", False),
    (TEAMS, "https://.logic.azure.com/<your-workflow-path>", False),
    (GOOGLE_CHAT, "https://chat.googleapis.com/<your-space-path>", True),
    (GOOGLE_CHAT, "http://chat.googleapis.com/<your-space-path>", False),
    (WEBHOOK, "https://127.0.0.1/x", False),
    (WEBHOOK, "https://1.1.1.1/x", True),
])
def test_validate_chat_host(transport, url, valid):
    config, secret = ({"url": url}, "") if transport is WEBHOOK else ({}, url)
    if valid:
        transport.validate_secret(config, secret)
    else:
        with pytest.raises(OutboundError, match="^not_allowed$"):
            transport.validate_secret(config, secret)
    policy = NetPolicy(allowed_hosts=("relay.northbrook.example",))
    override = "https://relay.northbrook.example:8443/<your-webhook-path>"
    transport.validate_secret({"url": override}, override, policy=policy)


def room_channel(client, kind="webhook", config=None, secret=None):
    response = client.post(BASE + "/channels", json={
        "name": "Northbrook room", "kind": kind,
        "config": ({"url": RELAY} if kind == "webhook" else {}) if config is None else config,
        "secret": secret,
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_room_api_secrets_test_send_and_rule_pairing(notices, monkeypatch, network):
    requests, answers = network
    monkeypatch.setenv("DATABASE_URL", "must-not-read")
    assert configuration_secret(SLACK, {"secret_env": "DATABASE_URL"}) is None
    wrong = notices.post(BASE + "/channels", json={"name": "Northbrook", "kind": "slack",
                          "config": {"secret_env": "DATABASE_URL"}})
    assert wrong.status_code == 422 and wrong.json()["detail"] == "Invalid notification channel settings"
    monkeypatch.setenv("LOGENTRA_NOTIFY_NORTHBROOK", SLACK_URL + "?placeholder=configured")
    saved = room_channel(notices, "slack", {"secret_env": "LOGENTRA_NOTIFY_NORTHBROOK"}, SLACK_URL)
    assert saved["describe"] == "hooks.slack.com" and saved["scope"] == "room"
    assert saved["secret_managed"] and saved["has_secret"] and not saved["built_in"]
    path = BASE + "/channels/" + saved["id"]
    assert "your-webhook-path" not in notices.get(path).text
    assert notices.patch(path, json={"secret": "https://evilhooks.slack.com/x"}).status_code == 422
    assert notices.post(path + "/test", json={"address": None}).status_code == 422
    public_dns(monkeypatch)
    assert notices.post(path + "/test", json={}).status_code == 200
    assert requests[0].url.query == b"placeholder=configured"
    assert "Logentra OS notification test" in requests[0].content.decode()
    assert notices.post(path + "/test", json={}).status_code == 429
    endpoint = room_channel(notices, secret="fictional-signing-example")
    assert endpoint["describe"] == "relay.northbrook.example" and "url" not in endpoint["config"]
    answers.append(403)
    error = notices.post(BASE + "/channels/" + endpoint["id"] + "/test", json={})
    assert error.status_code == 502 and error.json()["detail"] == "Provider rejected the request (HTTP 403)"
    assert requests[-1].headers["X-Logentra-Signature"] == "sha256=" + sign_payload(
        "fictional-signing-example", requests[-1].content)
    assert requests[-1].headers["X-Logentra-Event"] == "notification.test"
    assert json.loads(requests[-1].content)["id"] == requests[-1].headers["X-Logentra-Delivery-ID"]
    listing = notices.get(BASE + "/channels").json()
    catalogue = {entry["key"]: entry for entry in listing["catalogue"]}
    assert catalogue["slack"]["secret_label"] == "Webhook URL" and catalogue["slack"]["creatable"]
    assert not catalogue["inbox"]["creatable"]
    assert [entry["id"] for entry in listing["items"] if entry["built_in"]] == ["nch_inbox"]
    assert "fictional-signing-example" not in json.dumps(listing)
    with notices.app.state.SessionLocal() as db:
        audit = " ".join(item.detail or "" for item in db.query(AuditLog).filter(
            AuditLog.entity_id.in_((saved["id"], endpoint["id"]))))
    for value in ("your-webhook-path", "fictional-signing-example", RELAY):
        assert value not in audit
    rule_id = rule(notices, saved["id"], "*", "room", "-")["id"]
    ordinary = channel(notices)["id"]
    for patch in ({"channel_id": ordinary}, {"audience": "dynamic", "target": "assignee"}, {"target": "assignee"}):
        assert notices.patch(BASE + "/rules/" + rule_id, json=patch).json()["detail"] == "Choose a valid audience"
    assert notices.post(BASE + "/rules", json={"channel_id": ordinary, "audience": "room", "target": "-",
                        "type_key": "*"}).json()["detail"] == "Choose a valid audience"
    assert {item["id"]: item["scope"] for item in notices.get(BASE + "/rules").json()["channels"]}[saved["id"]] == "room"


def test_room_scope_throttle_and_privacy(notices, monkeypatch):
    cid = room_channel(notices)["id"]
    user(notices, "pump-tech")
    user(notices, "pump-viewer", role="viewer")
    site = notices.post("/api/sites", json={"name": "Northbrook Works", "areas": [{"name": "Pump House"}]}).json()
    other = notices.post("/api/sites", json={"name": "Northbrook Annex"}).json()
    area = site["areas"][0]["id"]
    unscoped = rule(notices, cid, "out_of_range", "room", "-")
    onsite = rule(notices, cid, "out_of_range", "room", "-", site_id=site["id"])
    in_area = rule(notices, cid, "out_of_range", "room", "-", site_id=site["id"], area_id=area)

    def reject(*_):
        pytest.fail("A room does not evaluate recipients or preferences")

    monkeypatch.setattr(outbox, "allowed", reject)
    monkeypatch.setattr(outbox, "opted_out", reject)
    cases = [
        (None, None, {unscoped["id"]}),
        (other["id"], None, {unscoped["id"]}),
        (site["id"], None, {unscoped["id"], onsite["id"]}),
        (site["id"], area, {unscoped["id"], onsite["id"], in_area["id"]}),
    ]
    factory = notices.app.state.SessionLocal
    for i, (site_id, area_id, expected) in enumerate(cases):
        draft = registry().types["out_of_range"].sample()
        draft = replace(draft, dedupe_key=f"reading-{i}", site_id=site_id, area_id=area_id)
        with factory.begin() as db:
            assert notify(db, "out_of_range", draft) == len(expected)
            assert notify(db, "out_of_range", draft) == 0
            deliveries = db.query(Delivery).filter_by(dedupe_key=draft.dedupe_key).all()
            assert {delivery.rule_id for delivery in deliveries} == expected
            for delivery in deliveries:
                assert delivery.user_id is None and delivery.target == f"room:{cid}"
                assert json.loads(delivery.meta)["facts"] == list(draft.facts)
                assert delivery.suppressed_count == 1
                delivery.created_at -= 3601
            db.flush()
            assert notify(db, "out_of_range", draft) == len(expected)
            refreshed = db.query(Delivery).filter_by(dedupe_key=draft.dedupe_key).order_by(Delivery.created_at.desc())
            assert any("1 similar since" in fact for fact in json.loads(refreshed.first().meta)["facts"])
        assert all(row["describe"] == "relay.northbrook.example" for row in rows(notices))
    with factory() as db:
        for definition in registry().types.values():
            sample = render(db, definition.sample())
            for formatter in (slack_payload, teams_payload, google_payload, webhook_payload):
                body = _body(formatter, sample).decode()
                assert "P-101" in body and "@" not in body
                assert not re.search(r"(?<!\w)\+?\d(?:[ .()-]*\d){9}(?!\w)", body)


def test_provider_payloads_and_limits():
    message = Message("P-101 <seal> & pump", "private text", "<p>private HTML</p>",
                      ("Area: Pump House",), "https://plant.northbrook.example/?view=equipment", "warning",
                      "ntf_northbrook", "out_of_range", 1767225600)
    def payload(formatter):
        return json.loads(_body(formatter, message))
    assert "&lt;seal&gt; &amp;" in payload(slack_payload)["text"]
    card = payload(teams_payload)["attachments"][0]["content"]
    assert card["type"] == "AdaptiveCard" and card["version"] == "1.4"
    assert card["body"][1]["text"] == "Severity: warning"
    assert "Area: Pump House" in payload(google_payload)["text"]
    assert payload(webhook_payload) == {
        "id": "ntf_northbrook", "type": "out_of_range", "severity": "warning",
        "title": message.subject, "facts": list(message.facts), "link": message.link,
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    excessive = replace(message, facts=tuple("🚰" * 600 for _ in range(30)))
    for formatter in (slack_payload, teams_payload, google_payload, webhook_payload):
        data = _body(formatter, excessive)
        assert len(data) <= 20_000 and b"and " in data and b" more" in data and b"private" not in data
    facts = json.loads(_body(webhook_payload, excessive))["facts"]
    assert 1 < len(facts) <= 20 and len(facts[0]) == 500 and facts[0].endswith("…")


def test_room_pacing_retry_replay_and_email(notices, monkeypatch, network):
    requests, answers = network
    public_dns(monkeypatch)
    clock = [ROOM_CLOCK]
    monkeypatch.setattr(outbox, "time", type("Clock", (), {
        "time": lambda _: clock[0], "monotonic": lambda _: clock[0],
    })())
    factory = notices.app.state.SessionLocal
    settings = notices.app.state.settings
    cid = room_channel(notices)["id"]
    rule(notices, cid, "workorder.created", "room", "-")
    ordinary = channel(notices)["id"]
    operator = user(notices, "pump-tech")
    rule(notices, ordinary, "workorder.closed", "user", operator["id"])
    sent = []
    monkeypatch.setattr(outbox, "send_notification",
                        _capture_email(outbox.send_notification, sent))
    with factory.begin() as db:
        for subject in ("Inspect P-101", "Check P-101"):
            notify(db, "workorder.created", replace(registry().types["workorder.created"].sample(), subject=subject))
        notify(db, "workorder.closed", registry().types["workorder.closed"].sample())
        for row in db.query(Delivery).filter_by(channel_id=ordinary):
            row.available_at += 0.25
    answers.extend([(429, {"Retry-After": "7200"}), 404, 204])
    assert outbox.dispatch_one(factory, settings)
    clock[0] += 0.25
    assert outbox.dispatch_one(factory, settings) and len(sent) == 1 and len(requests) == 1
    assert not outbox.dispatch_one(factory, settings)
    assert "X-Logentra-Signature" not in requests[0].headers
    with factory() as db:
        retrying = db.query(Delivery).filter_by(channel_id=cid, attempts=1).one()
        assert retrying.available_at == ROOM_CLOCK + 3600
        assert retrying.error == "Provider rejected the request (HTTP 429)"
    clock[0] += 0.75
    assert outbox.dispatch_one(factory, settings)
    dead = next(row for row in rows(notices) if row["state"] == "dead")
    assert dead["error"] == "Provider rejected the request (HTTP 404)" and dead["can_replay"]
    with factory.begin() as db:
        assert outbox.replay(db, dead["id"])
    clock[0] += 1
    assert outbox.dispatch_one(factory, settings)
    assert next(row for row in rows(notices) if row["id"] == dead["id"])["state"] == "delivered"


def _capture_email(send, sent):
    def capture(transport, config, secret, target, message, settings):
        if transport.key == "email":
            sent.append(message)
        else:
            send(transport, config, secret, target, message, settings)
    return capture


def test_chat_migration_keeps_existing_deliveries(database_url, settings):
    from alembic import command
    from logentra_server.app import create_app
    from logentra_server.database import alembic_config

    settings.database_url = database_url
    settings.role = "web"
    app = create_app(settings)
    engine = app.state.engine
    config = alembic_config(database_url, settings=settings)
    with app.state.SessionLocal.begin() as db:
        db.add(Delivery(id="ntf_northbrook", type_key="out_of_range", target="room:northbrook", subject="P-101",
                        body="", html="", dedupe_key="", created_at=0, state="dead", meta='{"facts":[]}'))
    try:
        command.downgrade(config, "0015_notification_inbox")
        assert "meta" not in {column["name"] for column in inspect(engine).get_columns("notification_deliveries")}
        with engine.connect() as conn:
            assert conn.execute(text("SELECT subject FROM notification_deliveries")).scalar_one() == "P-101"
    finally:
        command.upgrade(config, "0018_notification_presets")
    with app.state.SessionLocal() as db:
        assert db.get(Delivery, "ntf_northbrook").meta is None


@pytest.mark.parametrize("failure,expected,error", [
    (408, "pending", "Provider rejected the request (HTTP 408)"),
    (425, "pending", "Provider rejected the request (HTTP 425)"),
    (503, "pending", "Provider rejected the request (HTTP 503)"),
    (httpx.ReadTimeout("private provider URL"), "pending", "Connection to the notification provider failed"),
    ("dns", "pending", "Connection to the notification provider failed"),
    (302, "dead", "Provider rejected the request (HTTP 302)"),
    (403, "dead", "Provider rejected the request (HTTP 403)"),
    ("private", "dead", "Destination not allowed"),
    ("missing", "dead", "Channel is missing its address"),
    ("disabled", "skipped", "Channel or recipient is no longer eligible"),
    ("deleted", "skipped", "Channel or recipient is no longer eligible"),
])
def test_dispatch_failure_outcomes(notices, monkeypatch, network, failure, expected, error):
    public_dns(monkeypatch)
    requests, answers = network
    clock = [ROOM_CLOCK]
    monkeypatch.setattr(outbox, "time", type("Clock", (), {
        "time": lambda _: clock[0], "monotonic": lambda _: clock[0],
    })())
    cid = room_channel(notices)["id"]
    selected = rule(notices, cid, "workorder.created", "room", "-")
    factory = notices.app.state.SessionLocal
    settings = notices.app.state.settings
    settings.webhook_attempts = 2
    with factory.begin() as db:
        assert notify(db, "workorder.created", registry().types["workorder.created"].sample()) == 1
        if failure == "disabled":
            db.get(Channel, cid).enabled = 0
        elif failure == "missing":
            db.get(Channel, cid).config = "{}"
    if failure == "deleted":
        assert notices.delete(BASE + "/rules/" + selected["id"]).status_code == 200
        assert notices.delete(BASE + "/channels/" + cid).status_code == 200

    def dns_failure(*_args, **_kwargs):
        raise socket.gaierror("private address")

    if failure == "dns":
        monkeypatch.setattr(socket, "getaddrinfo", dns_failure)
    elif failure == "private":
        monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_k: [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 443)),
        ])
    elif isinstance(failure, (Exception, int)):
        answers.extend([failure, failure])

    assert outbox.dispatch_one(factory, settings)
    row = rows(notices)[0]
    assert (row["state"], row["error"], row["attempts"]) == (expected, error, 1)
    if expected == "pending":
        clock[0] += settings.webhook_backoff_seconds
        assert outbox.dispatch_one(factory, settings)
        row = rows(notices)[0]
        assert (row["state"], row["error"], row["attempts"]) == ("dead", error, 2)
    else:
        assert not outbox.dispatch_one(factory, settings)
    if isinstance(failure, str):
        assert not requests



def test_room_quiet_and_demo(notices):
    cid = room_channel(notices)["id"]
    rule(notices, cid, "workorder.created", "room", "-")
    factory = notices.app.state.SessionLocal
    with factory.begin() as db:
        db.add(WorkOrder(id="northbrook-order", title="Inspect P-101",
                         created_at="2026-01-01", updated_at="2026-01-01"))
        db.flush()
        event = WorkOrderCreated("northbrook-order", "2026-01-01", "manual")
        get_bus().publish(db, replace(event, quiet=True))
    assert not rows(notices)
    settings = notices.app.state.settings
    settings.demo_mode = True
    with factory.begin() as db:
        get_bus().publish(db, event)
    assert not rows(notices)
    assert not outbox.dispatch_one(factory, settings)
    assert notices.post(f"{BASE}/channels/{cid}/test", json={}).status_code == 409



@pytest.mark.parametrize("kind", ("slack", "teams", "google_chat"))
def test_chat_requires_address_or_environment_name(notices, kind):
    path = BASE + "/channels"
    payload = {"name": "Northbrook room", "kind": kind, "config": {}}
    response = notices.post(path, json=payload)
    assert response.status_code == 422
    assert response.json()["detail"] == "Enter the webhook URL or a secret environment variable"
    payload["config"]["secret_env"] = "LOGENTRA_NOTIFY_NORTHBROOK_ROOM"
    response = notices.post(path, json=payload)
    assert response.status_code == 201
    response = notices.patch(path + "/" + response.json()["id"], json={"config": {"secret_env": ""}})
    assert response.status_code == 422


def test_slack_plain_text_facts_are_literal_and_fallback_escapes_mentions():
    fact = "P-101: A & B < C > D <!channel> <!here> <@northbrook>"
    message = Message("Northbrook", "", "", (fact,))
    payload = json.loads(_body(slack_payload, message))
    assert payload["blocks"][-1]["text"] == {"type": "plain_text", "text": fact}
    assert "A &amp; B &lt; C &gt; D" in payload["text"]
    assert "&lt;!channel&gt; &lt;!here&gt; &lt;@northbrook&gt;" in payload["text"]
