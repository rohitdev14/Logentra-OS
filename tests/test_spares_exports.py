import csv
from io import StringIO

from sqlalchemy import event

from logentra_server import modules
from logentra_server.app import create_app
from logentra_server.models import AuditLog
from logentra_server.modules.spares import csvexport
from test_modules import browser
from test_spares_catalog import BASE, client as client, location, part, post
from test_spares_whereused import equipment, link_url


def exported(client, name, **params):
    response = client.get(f"{BASE}/{name}.csv", params=params)
    assert response.status_code == 200, response.text
    assert (
        response.headers["content-disposition"] == f'attachment; filename="{name}.csv"'
    )
    return response, list(csv.reader(StringIO(response.text)))


def test_csv_columns_quoting_safety_filters_and_cap(client, monkeypatch):
    item = part(
        client,
        "=P-101",
        name='Seal, "kit"',
        description="Line one\nLine two",
        manufacturer="+Northbrook",
        manufacturer_part_number="@Kit",
        category="-Pumps",
        unit_code="m",
    )
    eid = equipment(client, "P-101")
    assert client.put(link_url(eid, item["id"]), json={}).status_code == 200
    part(client, "OTHER")
    site = client.post(
        "/api/sites", json={"name": "Northbrook Works", "timezone": "America/New_York"}
    )
    assert site.status_code == 201, site.text
    room = post(
        client, "/storerooms", code="MAIN", name="Main store", site_id=site.json()["id"]
    )
    pair = {"part_id": item["id"], "storeroom_id": room["id"]}
    post(
        client,
        "/movements",
        **pair,
        kind="receipt",
        quantity="1.20",
        note="Private note",
        reference="@Ref",
    )
    post(
        client,
        "/movements",
        **pair,
        kind="adjustment",
        quantity="-0.10",
        reason="count",
    )
    assert (
        client.put(
            BASE + "/stock/levels",
            json=pair | {"minimum": "2.00", "reorder_quantity": "3.00"},
        ).status_code
        == 200
    )
    with client.app.state.SessionLocal() as db:
        before = db.query(AuditLog).count()
    _, rows = exported(client, "parts", equipment_id=eid, q="Seal", active="true")
    assert (
        rows[0]
        == "part_number name description category unit manufacturer manufacturer_part_number active on_hand_total storerooms_below_minimum".split()
    )
    assert rows[1:] == [
        [
            "'=P-101",
            'Seal, "kit"',
            "Line one\nLine two",
            "'-Pumps",
            "m",
            "'+Northbrook",
            "'@Kit",
            "true",
            "1.10",
            "1",
        ]
    ]
    _, rows = exported(client, "stock", storeroom_id=room["id"], below_minimum=True)
    assert (
        rows[0]
        == "part_number name storeroom_code storeroom site area unit on_hand minimum reorder_quantity below_minimum".split()
    )
    assert rows[1] == [
        "'=P-101",
        'Seal, "kit"',
        "MAIN",
        "Main store",
        "Northbrook Works",
        "",
        "m",
        "1.10",
        "2.00",
        "3.00",
        "true",
    ]
    _, rows = exported(client, "movements", kind="receipt", **pair)
    assert (
        rows[0]
        == "id created_at_utc created_at_local part_number storeroom_code kind quantity balance_after unit reason reference work_order_id actor".split()
    )
    assert rows[1][1] != rows[1][2] and rows[1][2][-6:] in ("-04:00", "-05:00")
    assert rows[1][6:8] == ["1.20", "1.20"] and rows[1][10] == "'@Ref"
    assert "Private note" not in str(rows)
    monkeypatch.setattr(csvexport, "MOVEMENT_LIMIT", 1)
    response, rows = exported(client, "movements")
    assert response.headers["X-Logentra-Truncated"] == "true"
    assert len(rows) == 2 and rows[1][6] == "-0.10"
    response, _ = exported(client, "movements", kind="receipt")
    assert "X-Logentra-Truncated" not in response.headers
    with client.app.state.SessionLocal() as db:
        assert db.query(AuditLog).count() == before


def test_csv_work_order_filter_and_constant_queries(client):
    pid = part(client)["id"]
    room = post(client, "/storerooms", code="MAIN", name="Main")["id"]
    order = client.post("/api/work-orders", json={"title": "Inspect P-101"}).json()[
        "id"
    ]
    data = {"part_id": pid, "storeroom_id": room, "quantity": 1}
    assert (
        client.post(f"{BASE}/work-orders/{order}/parts", json=data).status_code == 201
    )
    _, rows = exported(client, "movements", work_order_id=order)
    assert len(rows) == 2 and rows[1][11] == order
    engine = client.app.state.engine
    queries = []

    def count(_conn, _cursor, statement, _params, _context, _many):
        queries.append(statement)

    def measure():
        counts = []
        for name in ("parts", "stock", "movements"):
            queries.clear()
            exported(client, name)
            counts.append(len(queries))
        return counts

    event.listen(engine, "before_cursor_execute", count)
    try:
        initial = measure()
        for i in range(12):
            pid = part(client, f"REF-{i}")["id"]
            post(client, "/movements", **(data | {"part_id": pid}), kind="receipt")
        assert measure() == initial
    finally:
        event.remove(engine, "before_cursor_execute", count)


def test_export_scope_includes_only_visible_storerooms(settings):
    settings.role = "web"
    settings.auth_mode = "users"
    settings.bootstrap_admin_username = "admin"
    settings.bootstrap_admin_password = "northbrook-pass"
    with modules.use_modules(settings), browser(create_app(settings)) as client:

        def login(name):
            client.headers.pop("Authorization", None)
            response = client.post(
                "/api/auth/login",
                json={"username": name, "password": "northbrook-pass"},
            )
            client.headers["Authorization"] = "Bearer " + response.json()["token"]

        login("admin")
        local = location(client, "Northbrook Works")
        remote = location(client, "Northbrook Annex")
        item = part(client)
        for code, place, quantity in (("LOCAL", local, 2), ("REMOTE", remote, 7)):
            room = post(client, "/storerooms", code=code, name=code, **place)
            pair = {"part_id": item["id"], "storeroom_id": room["id"]}
            post(client, "/movements", **pair, kind="receipt", quantity=quantity)
            assert (
                client.put(
                    BASE + "/stock/levels", json=pair | {"minimum": 8}
                ).status_code
                == 200
            )
        assert (
            client.post(
                "/api/users",
                json={
                    "username": "tech",
                    "role": "technician",
                    "password": "northbrook-pass",
                    **local,
                },
            ).status_code
            == 201
        )
        login("tech")
        assert exported(client, "parts")[1][1][-2:] == ["2", "1"]
        assert [row[2] for row in exported(client, "stock")[1][1:]] == ["LOCAL"]
        assert [row[4] for row in exported(client, "movements")[1][1:]] == ["LOCAL"]
