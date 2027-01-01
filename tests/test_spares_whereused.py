from alembic import command
from sqlalchemy import inspect

from logentra_server import modules
from logentra_server.app import create_app
from logentra_server.auth import Principal
from logentra_server.database import alembic_config
from logentra_server.models import AuditLog
from logentra_server.modules.spares import MANIFEST, workorders
from logentra_server.utils import loads

from test_modules import browser, database_url as database_url
from test_spares_catalog import BASE, client as client, location, part, post


def equipment(client, tag, **scope):
    response = client.post("/api/equipment", json={"tag": tag, **scope})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def link_url(eid, pid):
    return f"{BASE}/equipment/{eid}/parts/{pid}"


def order_parts(client, eid=None):
    response = client.post(
        "/api/work-orders", json={"title": "P-101 service", "equipment_id": eid}
    )
    assert response.status_code == 201, response.text
    return BASE + "/work-orders/" + response.json()["id"] + "/parts"


def test_links_filters_audit_and_deletion(client):
    eid = equipment(client, "P-101")
    item = part(client, "SEAL")
    retired = part(client, "BELT", active=False)
    url = link_url(eid, item["id"])
    assert client.put(url, json={"note": "  Shelf A  "}).json()["note"] == "Shelf A"
    assert client.put(url, json={"note": "Shelf A"}).status_code == 200
    assert client.put(url, json={"note": " "}).json()["note"] is None
    assert client.put(url, json={"note": "x" * 501}).status_code == 400
    assert client.put(url, json={"quantity": 1}).status_code == 422
    assert client.put(link_url(eid, retired["id"]), json={}).status_code == 200
    assert client.put(link_url(eid, "missing"), json={}).status_code == 404
    assert client.put(link_url("missing", item["id"]), json={}).status_code == 404
    equipment_path = BASE + "/equipment/" + eid + "/parts"
    assert [
        (row["part_number"], row["active"])
        for row in client.get(equipment_path).json()["parts"]
    ] == [
        ("BELT", False),
        ("SEAL", True),
    ]
    assert (
        client.get(BASE + "/parts", params={"equipment_id": eid}).json()["total"] == 2
    )
    assert client.get(BASE + "/parts?equipment_id=missing").status_code == 404
    part_path = BASE + "/parts/" + item["id"]
    assert (
        client.get(part_path + "/equipment").json()["equipment"]
        == client.get(part_path).json()["equipment"]
    )
    assert client.delete(url).status_code == 200
    assert client.delete(url).status_code == 404
    with client.app.state.SessionLocal() as db:
        rows = (
            db.query(AuditLog)
            .filter_by(entity_type="spares_link", entity_id=f"{eid}:{item['id']}")
            .all()
        )
        assert {row.action: loads(row.detail) for row in rows} == {
            "spares_link_created": {"from": None, "to": {"note": "Shelf A"}},
            "spares_link_updated": {"from": {"note": "Shelf A"}, "to": {"note": None}},
            "spares_link_deleted": {"from": {"note": None}, "to": None},
        }
    assert client.delete(BASE + "/parts/" + retired["id"]).status_code == 200
    assert client.get(equipment_path).json()["parts"] == []
    assert client.put(url, json={}).status_code == 200
    room = post(client, "/storerooms", code="MAIN", name="Main")
    post(
        client,
        "/movements",
        kind="receipt",
        part_id=item["id"],
        storeroom_id=room["id"],
        quantity=2,
    )
    assert client.delete(part_path).status_code == 409
    assert client.delete("/api/equipment/" + eid).status_code == 200
    assert client.get(part_path).json()["equipment"] == []
    assert client.get(part_path).json()["stock"][0]["on_hand"] == 2


def test_suggestions_prefer_links_and_exclude_duplicates(client):
    eid = equipment(client, "P-101")
    room = post(client, "/storerooms", code="MAIN", name="Main")["id"]
    ids = [part(client, f"P-{i:02}")["id"] for i in range(12)]
    previous = order_parts(client, eid)
    for index, pid in enumerate(ids):
        assert (
            client.post(
                previous,
                json={"part_id": pid, "storeroom_id": room, "quantity": index + 1},
            ).status_code
            == 201
        )
    for pid in (ids[0], ids[2], ids[1]):
        assert client.put(link_url(eid, pid), json={}).status_code == 200
    assert (
        client.patch(f"{BASE}/parts/{ids[1]}", json={"active": False}).status_code
        == 200
    )
    target = order_parts(client, eid)
    assert client.get(target).json()["suggestions"] == [ids[0], ids[2], *ids[11:3:-1]]
    assert client.get(order_parts(client)).json()["suggestions"] == []
    with client.app.state.SessionLocal() as db:
        reader = Principal(mode="user", permissions={"spares.read", "workorders.read"})
        assert workorders.detail(db, reader, target.split("/")[-2])["suggestions"] == []


def test_whereused_migration_only_removes_links(database_url, settings):
    settings.database_url = database_url
    settings.role = "web"
    with modules.use_modules(settings):
        app = create_app(settings)
        config = alembic_config(database_url, settings=settings)
        before = set(inspect(app.state.engine).get_table_names())
        assert "spares_equipment_parts" in before
        command.downgrade(config, "spares_0002_stock_ledger")
        assert set(inspect(app.state.engine).get_table_names()) == before - {
            "spares_equipment_parts"
        }
        command.upgrade(config, "spares_0003_where_used")
        assert set(inspect(app.state.engine).get_table_names()) == before


def test_demo_seed_keeps_existing_notes_and_links(client):
    assert client.post("/api/demo").status_code == 200
    url = link_url("eq_p101", "part_demo_02")
    assert (
        client.get(BASE + "/equipment/eq_p101/parts").json()["parts"][0]["part_id"]
        == "part_demo_02"
    )
    assert client.put(url, json={"note": "Edited example"}).status_code == 200
    extra = link_url("eq_tk03", "part_demo_01")
    assert client.put(extra, json={"note": "User link"}).status_code == 200
    with client.app.state.SessionLocal.begin() as db:
        MANIFEST.seed_demo(
            modules.DemoContext(db, client.app.state.storage, "demo", None, ())
        )
    assert (
        client.get(BASE + "/equipment/eq_p101/parts").json()["parts"][0]["note"]
        == "Edited example"
    )
    assert len(client.get(BASE + "/equipment/eq_tk03/parts").json()["parts"]) == 2
    assert client.get(BASE + "/stock?below_minimum=true").json()["total"] == 2


def test_link_permissions_and_equipment_scope(settings):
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
        a = equipment(client, "P-101", **local)
        b = equipment(client, "P-102", **remote)
        pid = part(client)["id"]
        for eid in (a, b):
            assert client.put(link_url(eid, pid), json={}).status_code == 200
        for name, role in (
            ("lead", "supervisor"),
            ("tech", "technician"),
            ("viewer", "viewer"),
        ):
            assert (
                client.post(
                    "/api/users",
                    json={
                        "username": name,
                        "role": role,
                        "password": "northbrook-pass",
                        **local,
                    },
                ).status_code
                == 201
            )
        login("lead")
        assert client.put(link_url(a, pid), json={"note": "Local"}).status_code == 200
        assert client.put(link_url(b, pid), json={}).status_code == 404
        assert client.delete(link_url(b, pid)).status_code == 404
        assert client.get(BASE + "/equipment/" + b + "/parts").status_code == 404
        assert [
            row["equipment_id"]
            for row in client.get(f"{BASE}/parts/{pid}/equipment").json()["equipment"]
        ] == [a]
        login("tech")
        assert client.get(BASE + "/equipment/" + a + "/parts").status_code == 200
        assert client.put(link_url(a, pid), json={}).status_code == 403
        assert client.delete(link_url(a, pid)).status_code == 403
        for name in ("parts", "stock", "movements"):
            assert client.get(f"{BASE}/{name}.csv").status_code == 200
        login("viewer")
        assert client.get(BASE + "/equipment/" + a + "/parts").status_code == 403
        for name in ("parts", "stock", "movements"):
            assert client.get(f"{BASE}/{name}.csv").status_code == 403
