from concurrent.futures import ThreadPoolExecutor

from logentra_server.models import AuditLog
from logentra_server.utils import loads
from test_spares_catalog import BASE, client as client, part, post


def setup_order(client, unit="ea"):
    order = client.post("/api/work-orders", json={"title": "P-101 service"}).json()
    room = post(client, "/storerooms", code="MAIN", name="Main")
    item = part(client, unit_code=unit)
    return order["id"], {"part_id": item["id"], "storeroom_id": room["id"]}


def test_issue_return_and_unlink(client):
    wid, stock = setup_order(client, "m")
    path = BASE + f"/work-orders/{wid}/parts"
    for invalid in (0, -1, "1e2", "1.001", 1000001, True):
        assert client.post(path, json=stock | {"quantity": invalid}).status_code == 400
    issue = stock | {"quantity": "2.50", "idempotency_key": "issue"}
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda _: client.post(path, json=issue), range(2)))
    assert sorted(r.status_code for r in replies) == [200, 201]
    assert replies[0].json() == replies[1].json()
    movement = replies[0].json()["movements"][0]
    assert movement["reference"] == movement["work_order_id"] == wid
    assert movement["quantity"] == -2.5 and replies[0].json()["negative"]
    assert client.post(path, json=issue | {"quantity": 4}).status_code == 409
    for kind in ("issue", "return"):
        assert client.post(BASE + "/movements", json=issue | {"kind": kind}).status_code == 422
    assert client.post(path + "/return", json=stock | {"quantity": 3}).status_code == 409
    room = post(client, "/storerooms", code="OTHER", name="Other")
    assert (
        client.post(path + "/return", json=stock | {"storeroom_id": room["id"], "quantity": 1}).status_code
        == 409
    )
    assert client.post(path + "/return", json=stock | {"quantity": 1}).status_code == 201
    assert client.get(path).json()["items"][0]["net"] == 1.5
    order_path = "/api/work-orders/" + wid
    assert client.get(order_path).json()["extensions"]["spares.parts"][0]["quantity"] == 1.5
    assert client.get(BASE + "/movements", params={"work_order_id": wid}).json()["total"] == 2
    assert client.delete(order_path).status_code < 300
    rows = client.get(BASE + "/movements").json()["items"]
    assert all(row["reference"] == wid and row["work_order_id"] is None for row in rows)
    assert client.get(BASE + "/stock").json()["items"][0]["on_hand"] == -1.5


def test_unchanged_count_idempotency_and_audit(client):
    wid, stock = setup_order(client)
    moves = BASE + "/movements"
    order = BASE + f"/work-orders/{wid}/parts"
    count = stock | {"kind": "count", "quantity": 0}
    assert client.post(moves, json=count).json()["unchanged"]
    count["idempotency_key"] = "same"
    original = client.post(moves, json=count)
    assert original.status_code == 201 and original.json()["unchanged"]
    post(client, "/movements", **stock, kind="receipt", quantity=5, idempotency_key="receipt")
    replay = client.post(moves, json=count)
    assert replay.status_code == 200 and replay.json() == original.json()
    assert client.post(moves, json=count | {"quantity": 1}).status_code == 409
    for key in ("same", "receipt"):
        assert client.post(order, json=stock | {"quantity": 1, "idempotency_key": key}).status_code == 409

    other = post(client, "/storerooms", code="OTHER", name="Other")
    post(client, "/movements", **stock, kind="transfer", quantity=1, to_storeroom_id=other["id"])
    assert client.post(order, json=stock | {"quantity": 1}).status_code == 201
    assert client.post(order + "/return", json=stock | {"quantity": 1}).status_code == 201
    assert client.put(BASE + "/stock/levels", json=stock | {"minimum": 3}).status_code == 200
    post(client, "/movements", **stock, kind="adjustment", quantity=1, reason="correction")
    post(client, "/movements", **stock, kind="count", quantity=2)
    assert client.patch(BASE + "/settings", json={"negative_stock": "block"}).status_code == 200
    assert client.post(BASE + "/integrity/rebuild").status_code == 200

    with client.app.state.SessionLocal() as db:
        entries = (
            db.query(AuditLog).filter(AuditLog.entity_type.in_(("spares_stock", "spares_idempotency"))).all()
        )
        assert sorted(row.action for row in entries) == [
            "spares_adjustment",
            "spares_count",
            "spares_idempotency",
            "spares_levels",
            "spares_rebuild",
            "spares_settings",
        ]
        for row in entries:
            if row.action != "spares_idempotency":
                assert set(loads(row.detail)) == {"from", "to"}


def test_demo_consumption(client):
    assert client.post("/api/demo").status_code == 200
    rows = client.get(BASE + "/movements?kind=issue").json()["items"]
    assert len(rows) == 3
    closed = [
        row
        for row in rows
        if client.get(BASE + f"/work-orders/{row['work_order_id']}/parts").json()["locked"]
    ]
    assert len(closed) == 2
    body = {key: closed[0][key] for key in ("part_id", "storeroom_id")} | {"quantity": 1}
    path = BASE + f"/work-orders/{closed[0]['work_order_id']}/parts"
    assert client.post(path, json=body).status_code == 409
    assert client.post(path + "/return", json=body).status_code == 409


def test_work_order_webhook_and_batched_payload(client):
    from sqlalchemy import event
    from logentra_server.auth import Principal
    from logentra_server.models import WebhookDelivery, WorkOrder
    from logentra_server.work_order_extensions import payloads
    from logentra_server.modules.spares.workorders import parts_payload

    wid, stock = setup_order(client)
    path = "/api/work-orders/" + wid
    order_parts = BASE + f"/work-orders/{wid}/parts"
    assert (
        client.post(
            "/api/webhooks",
            json={
                "url": "http://127.0.0.1:9/fictional",
                "events": ["workorder.updated"],
            },
        ).status_code
        == 201
    )
    assert client.patch(path, json={"status": "done"}).status_code == 200
    assert client.post(order_parts, json=stock | {"quantity": 1}).status_code == 201
    assert client.patch(path, json={"title": "P-101 service completed"}).status_code == 200
    assert client.post("/api/work-orders", json={"title": "Check Pump House"}).status_code == 201
    with client.app.state.SessionLocal() as db:
        order_data = [loads(row.payload)["work_order"] for row in db.query(WebhookDelivery)]
        assert any(
            row["extensions"]["spares.parts"] and row["extensions"]["spares.parts"][0]["quantity"] == 1
            for row in order_data
        )
        orders = db.query(WorkOrder).all()
        queries = []

        def count(*args):
            queries.append(args[2])

        connection = db.connection()
        event.listen(connection, "before_cursor_execute", count)
        try:
            for batch in (orders[:1], orders):
                queries.clear()
                assert set(parts_payload(db, batch)) == {order.id for order in batch}
                assert len(queries) == 1
        finally:
            event.remove(connection, "before_cursor_execute", count)
        values = payloads(db, orders, Principal(mode="user", permissions={"workorders.read"}))
        assert all("spares.parts" not in value for value in values.values())


def test_issue_negative_policy_and_inactive_stock(client):
    wid, stock = setup_order(client)
    path = BASE + f"/work-orders/{wid}/parts"
    payload = stock | {"quantity": 1}
    assert client.patch(BASE + "/settings", json={"negative_stock": "block"}).status_code == 200
    denied = client.post(path, json=payload)
    assert denied.status_code == 409 and "Available quantity: 0" in denied.text
    assert (
        client.patch(BASE + "/storerooms/" + stock["storeroom_id"], json={"active": False}).status_code == 200
    )
    assert client.post(path, json=payload).status_code == 409
    assert (
        client.patch(BASE + "/storerooms/" + stock["storeroom_id"], json={"active": True}).status_code == 200
    )
    post(client, "/movements", **stock, kind="receipt", quantity=2)
    assert client.post(path, json=payload).status_code == 201
    assert client.patch(BASE + "/parts/" + stock["part_id"], json={"active": False}).status_code == 200
    assert client.post(path, json=payload).status_code == 409
    assert client.post(path + "/return", json=payload).status_code == 409


def test_work_order_permissions_and_scope(settings):
    from logentra_server import modules
    from logentra_server.app import create_app
    from test_modules import browser
    from test_spares_catalog import location

    settings.role = "web"
    settings.auth_mode = "users"
    settings.bootstrap_admin_username = "admin"
    settings.bootstrap_admin_password = "northbrook-pass"
    with modules.use_modules(settings), browser(create_app(settings)) as api:

        def sign_in(name):
            response = api.post("/api/auth/login", json={"username": name, "password": "northbrook-pass"})
            assert response.status_code == 200
            api.headers["Authorization"] = "Bearer " + response.json()["token"]

        sign_in("admin")
        local = location(api, "Northbrook Works")
        remote = location(api, "Northbrook Annex")
        asset = api.post("/api/equipment", json={"tag": "P-101", **local}).json()
        other = api.post("/api/equipment", json={"tag": "P-102", **remote}).json()
        room = post(api, "/storerooms", code="MAIN", name="Main", **local)
        outside = post(api, "/storerooms", code="ANNEX", name="Annex", **remote)
        item = part(api)

        def order(pid):
            response = api.post("/api/work-orders", json={"title": "Service pump", "equipment_id": pid})
            assert response.status_code == 201
            return BASE + "/work-orders/" + response.json()["id"] + "/parts"

        path, hidden = order(asset["id"]), order(other["id"])
        role = api.post(
            "/api/roles",
            json={
                "name": "Parts reader",
                "permissions": ["workorders.read", "spares.read", "workorders.create"],
            },
        )
        assert role.status_code == 201, role.text
        users = {
            "tech": {"role": "technician", **local},
            "lead": {"role": "supervisor"},
            "viewer": {"role": "viewer"},
            "reader": {"role_id": role.json()["id"]},
        }
        for name, fields in users.items():
            result = api.post("/api/users", json={"username": name, "password": "northbrook-pass", **fields})
            assert result.status_code == 201, result.text
        data = {"part_id": item["id"], "storeroom_id": room["id"], "quantity": 1}
        for name, allowed in (("tech", True), ("lead", True), ("reader", False), ("viewer", False)):
            sign_in(name)
            result = api.get(path)
            assert result.status_code == (403 if name == "viewer" else 200)
            if result.status_code == 200:
                assert result.json()["can_issue"] is allowed
            assert api.post(path, json=data).status_code == (201 if allowed else 403)
            assert api.post(path + "/return", json=data).status_code == (201 if allowed else 403)
            if name == "tech":
                assert api.get(hidden).status_code == 404
                assert api.post(hidden, json=data).status_code == 404
                assert api.post(path, json=data | {"storeroom_id": outside["id"]}).status_code == 404
