import asyncio
import json
from dataclasses import replace
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from logentra_edge import INGEST_PERMISSIONS
from logentra_edge.config import load_connection
from logentra_edge.errors import EdgeError
from logentra_edge.outbox import Outbox
from logentra_edge.poller import poll_device
from logentra_edge.sender import Sender
from logentra_server.app import create_app
from logentra_server.auth import BUILTIN_ROLES
from logentra_server.models import Role
from test_auth import _auth
from test_edge_config import config, point_map  # noqa: F401
from test_edge_poller import configured_device, simulator, until
from test_mcp_integration import admin, create_user, issue, users  # noqa: F401


def test_ingest_can_only_write_readings(users, admin):
    assert INGEST_PERMISSIONS == set(BUILTIN_ROLES["ingest"][1])
    admin_headers = _auth(admin["token"])
    assert users.post("/api/demo", headers=admin_headers).status_code == 200
    role = next(role for role in users.get("/api/roles", headers=admin_headers).json() if role["name"] == "ingest")
    assert role["permissions"] == ["readings.write"] and role["built_in"]
    url = f"/api/roles/{role['id']}"
    assert users.patch(url, headers=admin_headers, json={"permissions": ["users.manage"]}).status_code == 400
    assert users.delete(url, headers=admin_headers).status_code == 400
    service = create_user(users, admin, username="edge", role="ingest")
    for owner in (service, admin["user"]):
        key = issue(users, admin, owner, role="ingest")["key"]
        headers = _auth(key)
        identity = users.get("/api/auth/me", headers=headers)
        assert identity.json()["permissions"] == ["readings.write"]
        reading = {"tag": "P-101", "parameter": "flow", "value": 1}
        assert users.post("/api/readings", headers=headers, json=reading).status_code == 201
        assert users.post("/api/readings/bulk", headers=headers, json={"readings": [reading]}).json()["added"] == 1
        for method, path in (("GET", "equipment"), ("GET", "readings"), ("POST", "work-orders"), ("GET", "users")):
            assert users.request(method, f"/api/{path}", headers=headers, json={"title": "Inspect P-101"}).status_code == 403


def test_ingest_added_to_existing_database(settings):
    with TestClient(create_app(settings)) as client:
        with client.app.state.SessionLocal.begin() as db:
            assert db.query(Role).filter_by(name="ingest").delete() == 1
    with TestClient(create_app(settings)) as client:
        with client.app.state.SessionLocal() as db:
            role = db.query(Role).filter_by(name="ingest").one()
            assert role.built_in and json.loads(role.permissions) == ["readings.write"]


def connection(token):
    return load_connection({"LOGENTRA_URL": "http://127.0.0.1", "LOGENTRA_TOKEN": token})


@pytest.mark.asyncio
async def test_simulator_real_ingest_and_lost_response(users, admin, config):
    admin_headers = _auth(admin["token"])
    assert users.post("/api/demo", headers=admin_headers).status_code == 200
    service = create_user(users, admin, username="edge", role="ingest")
    key = issue(users, admin, service, role="ingest")["key"]
    now = [1700000000.0]
    outbox = Outbox(config, now=lambda: now[0])
    posts = []

    def proxy(request):
        response = users.request(request.method, request.url.path, content=request.content, headers=dict(request.headers))
        if request.url.path.endswith("/bulk"):
            posts.append(request.content)
            if len(posts) == 1:
                assert response.json()["added"] == 2, response.text
                raise httpx.ReadTimeout("lost response")
            assert all(item["duplicate"] for item in response.json()["results"])
        return httpx.Response(response.status_code, content=response.content)

    with httpx.Client(base_url="http://127.0.0.1", transport=httpx.MockTransport(proxy)) as http:
        sender = Sender(connection(key), config, outbox, http, monotonic=lambda: now[0])
        direct = Sender(connection(key), config, client=users)
        direct.startup()
        try:
            async with simulator([]) as port:
                device = configured_device(config, port)
                flow = device.points[0]
                second = replace(flow, id="p101-edge-sample", parameter="edge-sample", unit=None)
                device = replace(device, points=(flow, second))
                stop = asyncio.Event()
                task = asyncio.create_task(poll_device(config, device, outbox, sender, stop, wall=lambda: now[0]))
                try:
                    await until(lambda: outbox.status()["depth"] == 2)
                finally:
                    stop.set()
                    await task
            await asyncio.to_thread(sender.flush)
            assert outbox.status()["depth"] == 2
            now[0] += 2
            await asyncio.to_thread(sender.flush)
            assert outbox.status()["depth"] == 0 and posts[0] == posts[1]
        finally:
            outbox.close()
    payload = users.get("/api/readings", headers=admin_headers, params={"source": "modbus"}).json()
    samples = payload["readings"]
    assert all(row["source"] == "modbus" for row in samples)
    assert len(samples) == 2
    assert len({reading["entry_id"] for reading in samples}) == 1
    assert all(row["quality"] == "good" and row["entered_by"] == "edge:northbrook-edge-1" for row in samples)
    assert next(row for row in samples if row["parameter"] == "flow")["unit"] == "m³/h"
    logs = users.get("/api/logs", headers=admin_headers, params={"tag": "P-101", "from": "2023-11-14T22:13:20Z",
                                                                  "to": "2023-11-14T22:13:21Z"}).json()
    line, = logs["items"]
    assert line["readings"] == {"flow": 1.0, "edge-sample": 1.0}


def test_broad_refusal_against_real_app(users, admin, config, settings):
    def verify(client, key):
        with pytest.raises(EdgeError, match="can do more"):
            Sender(connection(key), config, client=client).startup()
        with patch("logentra_edge.sender.log.warning") as warning:
            Sender(replace(connection(key), allow_broad=True), config, client=client).startup()
        warning.assert_called_once()
        assert "Broad token override" in warning.call_args.args[0]

    for key in (issue(users, admin)["key"], "legacy-fixture-only"):
        verify(users, key)
    with TestClient(create_app(settings), base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as open_app:
        verify(open_app, "placeholder")


def test_scoped_ingest(users, admin):
    headers = _auth(admin["token"])
    assert users.post("/api/demo", headers=headers).status_code == 200
    assert users.patch("/api/equipment/eq_p101", headers=headers, json={"area_id": "area_nbk_1"}).status_code == 200
    assert users.patch("/api/equipment/eq_ahu12", headers=headers, json={"area_id": "area_nbk_2"}).status_code == 200
    service = create_user(users, admin, username="scoped-edge", role="ingest",
                          site_id="site_northbrook", area_id="area_nbk_1")
    scoped = _auth(issue(users, admin, service, role="ingest")["key"])
    me = users.get("/api/auth/me", headers=scoped).json()
    assert me["permissions"] == ["readings.write"] and me["area_id"] == "area_nbk_1"
    reading = {"parameter": "flow", "value": 1, "source": "modbus"}
    assert users.post("/api/readings", headers=scoped, json={**reading, "equipment_id": "eq_p101"}).status_code == 201
    assert users.post("/api/readings", headers=scoped, json={**reading, "equipment_id": "eq_ahu12"}).status_code == 404
    assert users.post("/api/readings", headers=scoped, json={
        **reading, "equipment_id": "eq_p101", "parameter": "unknown-edge-parameter",
    }).status_code == 403


def test_sender_dead_letters_an_all_unknown_tag_batch(users, admin, config):
    service = create_user(users, admin, username="northbrook-edge", role="ingest")
    key = issue(users, admin, service, role="ingest")["key"]
    store = Outbox(config)
    try:
        point = replace(config.devices[0].points[0], target="P-999")
        store.enqueue(config.edge_id, point, 1.0, 1700000000000)
        row, = store.due(1)
        response = users.post("/api/readings/bulk", headers=_auth(key), json={"readings": [json.loads(row.payload)]})
        assert response.status_code == 200
        body = response.json()
        assert "results" not in body
        assert (body["added"], body["skipped"], body["skipped_items"][0]["reason"]) == (0, 1, "unknown_equipment")

        Sender(connection(key), config, store, users).flush()

        assert store.status()["depth"] == 0
        assert store.status()["last_push_at"] is None
        with store.transaction() as db:
            assert db.execute("SELECT idem_key, reason FROM dead").fetchall() == [(row.idem_key, "unknown_equipment")]
    finally:
        store.close()
