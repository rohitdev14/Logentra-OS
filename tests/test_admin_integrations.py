from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from logentra_server.app import create_app
from logentra_server.models import OutboundWebhook, WebhookDelivery
from test_modules import database_url as database_url


def test_webhook_configuration_and_show_once_secret(settings, monkeypatch):
    settings.webhook_private_destinations = False

    def resolve_test_host(host, port, **_kwargs):
        address = {"northbrook.example": "93.184.216.34", "private.northbrook.example": "127.0.0.1"}[host]
        return [(None, None, None, "", (address, port))]

    monkeypatch.setattr("logentra_server.events.socket.getaddrinfo", resolve_test_host)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        path = "/api/webhooks"
        url = "https://northbrook.example/events"
        created = client.post(path, json={"url": url, "secret": "fictional-signing-value", "events": ["*"]})
        assert created.status_code == 201, created.text
        assert created.headers["Cache-Control"] == "no-store"
        hook = created.json()
        assert hook["secret"] == "fictional-signing-value" and hook["has_secret"]
        endpoint = f"{path}/{hook['id']}"
        changed = client.patch(endpoint, json={
            "url": url + "/new", "secret": "", "events": ["out_of_range", "record.approved"], "enabled": False,
        })
        assert changed.status_code == 200, changed.text
        assert changed.json()["url"] == url + "/new"
        assert changed.json()["events"] == ["out_of_range", "record.approved"]
        assert changed.json()["enabled"] is False and "secret" not in changed.json()
        assert changed.json()["has_secret"]
        with app.state.SessionLocal() as db:
            assert db.get(OutboundWebhook, hook["id"]).secret == "fictional-signing-value"
        rotated = client.patch(endpoint, json={"generate_secret": True, "enabled": True})
        assert rotated.status_code == 200, rotated.text
        assert rotated.json()["enabled"] is True
        assert len(rotated.json()["secret"]) >= 32
        assert rotated.headers["Cache-Control"] == "no-store"
        unsigned = client.post(path, json={"url": url})
        assert unsigned.status_code == 201
        assert unsigned.json()["has_secret"] is False and "secret" not in unsigned.json()

        for invalid in ({"url": "file:///events"}, {"url": "https://private.northbrook.example/events"},
                        {"events": ["unknown"]}, {"secret": "manual", "generate_secret": True}):
            assert client.patch(endpoint, json=invalid).status_code == 422
            assert client.post(path, json={"url": url, **invalid}).status_code == 422
        paged = client.get(path, params={"page": 1, "page_size": 1}).json()
        assert paged["total"] == 2 and {"*", "workorder.updated"} <= set(paged["event_catalogue"])
        assert len(paged["items"]) == 1
        for row in [client.get(endpoint).json(), *client.get(path).json(), *paged["items"]]:
            assert "secret" not in row
        assert client.delete(endpoint).status_code == 200
        assert client.get(endpoint).status_code == 404
        audit = client.get("/api/audit", params={"entity_type": "webhook", "entity_id": hook["id"]})
        assert {row["action"] for row in audit.json()} == {"create", "update", "delete"}
        assert hook["secret"] not in audit.text and rotated.json()["secret"] not in audit.text


def test_delivery_filters_replay_and_health(client):
    client.app.state.delivery_worker.stop()
    hook = client.post("/api/webhooks", json={"url": "http://127.0.0.1:9/hooks"}).json()
    disabled = client.post("/api/webhooks", json={"url": hook["url"], "enabled": False}).json()
    with client.app.state.SessionLocal.begin() as db:
        for number, (webhook_id, state, replays) in enumerate([
            (hook["id"], "dead", 1), (hook["id"], "dead", 3), (hook["id"], "delivered", 0),
            (disabled["id"], "dead", 0), (hook["id"], "dead", 0),
        ]):
            db.add(WebhookDelivery(id=f"northbrook-delivery-{number}", webhook_id=webhook_id, event="out_of_range",
                                   state=state, replays=replays, created_at=f"2026-01-01T00:00:0{number}Z"))
    path = "/api/webhooks/deliveries"
    params = {"webhook_id": hook["id"], "state": "dead"}
    latest = client.get(path, params={**params, "limit": 1}).json()
    assert [row["id"] for row in latest] == ["northbrook-delivery-4"]
    page = client.get(path, params={**params, "page": 2, "page_size": 2}).json()
    assert page["total"] == 3 and page["items"][0]["id"] == "northbrook-delivery-0"
    assert page["items"][0]["can_replay"]
    assert client.get(path, params={"webhook_id": disabled["id"]}).json()[0]["can_replay"] is False
    for suffix, expected in ((1, 409), (2, 409), (3, 409), (9, 404), (0, 202), (0, 409)):
        response = client.post(f"{path}/northbrook-delivery-{suffix}/replay", json={"reason": "Receiver restored"})
        assert response.status_code == expected, response.text
    assert client.post(f"{path}/northbrook-delivery-4/replay", json={"reason": "   "}).status_code == 422
    health = client.get("/api/integrations/health").json()
    assert set(health) == {"mqtt_enabled", "mqtt_connected", "delivery_worker", "deliveries", "notifications"}
    assert health["deliveries"] == {"dead": 3, "delivered": 1, "pending": 1}


@pytest.fixture
def area_client(settings, database_url):
    settings.database_url = database_url
    with TestClient(create_app(settings), base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        yield client


def test_areas_and_equipment_location(area_client):
    client = area_client
    site = client.post("/api/sites", json={"name": "Northbrook Works"}).json()
    area_path = f"/api/sites/{site['id']}/areas"
    area_response = client.post(area_path, json={"name": "Pump Bay", "code": "PB"})
    assert area_response.status_code == 201, area_response.text
    area = area_response.json()
    endpoint = f"{area_path}/{area['id']}"
    renamed = client.patch(endpoint, json={"name": "Pump House", "code": None})
    assert renamed.status_code == 200
    assert (renamed.json()["name"], renamed.json()["code"]) == ("Pump House", "")
    assert client.patch(endpoint, json={"site_id": "other"}).status_code == 422
    other = client.post("/api/sites", json={"name": "Northbrook Annex"}).json()
    assert client.delete(f"/api/sites/{other['id']}/areas/{area['id']}").status_code == 404
    location = {"site_id": site["id"], "area_id": area["id"]}
    equipment = client.post("/api/equipment", json={"tag": "P-101"}).json()
    equipment_path = f"/api/equipment/{equipment['id']}"
    assert client.patch(equipment_path, json=location).json()["area_id"] == area["id"]
    blocked = client.delete(endpoint)
    assert blocked.status_code == 409 and "equipment" in blocked.json()["detail"]
    assert client.patch(equipment_path, json={"site_id": None, "area_id": None}).json()["site_id"] is None
    assert client.put("/api/sync", json={"equipment": [{**equipment, **location}]}).status_code == 200
    assert client.get(equipment_path).json()["area_id"] == area["id"]
    assert client.patch(equipment_path, json={"site_id": None, "area_id": None}).status_code == 200
    order = client.post("/api/work-orders", json={"title": "Inspect P-101", **location})
    assert order.status_code == 201, order.text
    blocked = client.delete(endpoint)
    assert blocked.status_code == 409 and "work orders" in blocked.json()["detail"]
    assert client.delete(f"/api/work-orders/{order.json()['id']}").status_code == 200
    user = client.post("/api/users", json={"username": "operator", "password": "northbrook-example", **location}).json()
    blocked = client.delete(endpoint)
    assert blocked.status_code == 409 and "users" in blocked.json()["detail"]
    assert client.patch(f"/api/users/{user['id']}", json={"site_id": None, "area_id": None}).status_code == 200
    from logentra_server.models import Document
    from logentra_server.shift_models import Crew, Handover, RosterEntry, Shift, ShiftDefinition, ShiftPattern

    stamp = "2026-01-01T00:00:00Z"
    day = "2026-01-01"
    factory = client.app.state.SessionLocal
    with factory.begin() as db:
        db.add(Crew(id="pump-crew", site_id=site["id"], name="Pump crew"))
        db.add(ShiftPattern(id="pump-pattern", site_id=site["id"], name="Pump shifts", timezone="UTC",
                            created_at=stamp, updated_at=stamp))
        db.flush()
        db.add(ShiftDefinition(id="pump-definition", pattern_id="pump-pattern", code="A", name="Day shift",
                               start_time="00:00", duration_minutes=480))
        db.flush()
        db.add(Shift(id="pump-shift", site_id=site["id"], date=day, starts_at=stamp,
                     ends_at="2026-01-01T08:00:00Z", crew_id="pump-crew", shift_definition_id="pump-definition",
                     status="open"))
    references = (
        (Document(id="pump-document", title="Pump inspection", created_at=stamp, updated_at=stamp, **location), "documents"),
        (RosterEntry(id="pump-roster", shift_definition_id="pump-definition", date=day, area_id=area["id"],
                     crew_id="pump-crew"), "roster entries"),
        (Handover(id="pump-handover", outgoing_shift_id="pump-shift", version=1, status="draft",
                  summary="", **location), "handovers"),
    )
    for reference, kind in references:
        reference_id = reference.id
        with factory.begin() as db:
            db.add(reference)
        blocked = client.delete(endpoint)
        assert blocked.status_code == 409 and kind in blocked.json()["detail"]
        with factory.begin() as db:
            db.get(type(reference), reference_id).area_id = None
    with factory.begin() as db:
        db.get(Shift, "pump-shift").area_id = area["id"]
    blocked = client.delete(endpoint)
    assert blocked.status_code == 409 and "shifts" in blocked.json()["detail"]
    with factory.begin() as db:
        db.get(Shift, "pump-shift").area_id = None
    assert client.delete(endpoint).status_code == 200
    assert client.delete(endpoint).status_code == 404
    audit = client.get("/api/audit", params={"entity_type": "area", "entity_id": area["id"]}).json()
    assert {row["action"] for row in audit} == {"create", "update", "delete"}
