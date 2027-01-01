import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import inspect

from logentra_server import modules
from logentra_server.app import create_app
from logentra_server.database import alembic_config, migration_revisions
from logentra_server.models import AuditLog, User
from logentra_server.modules.spares import MANIFEST, catalog
from logentra_server.modules.spares.models import Setting, Unit
from logentra_server.utils import loads

from test_modules import browser, database_url as database_url

BASE = "/api/spares"
TABLES = {"spares_equipment_parts", "spares_stock_levels", "spares_movements", "spares_units", "spares_parts", "spares_storerooms", "spares_settings"}
HEADS = {"pm_0003_overdue_notice", "rel_0002_failure_records", "spares_0003_where_used"}


@pytest.fixture
def client(settings):
    settings.role = "web"
    with modules.use_modules(settings), browser(create_app(settings)) as client:
        yield client


def post(client, path, **values):
    response = client.post(BASE + path, json=values)
    assert response.status_code == 201, response.text
    return response.json()


def part(client, number="PUMP-SEAL", **values):
    return post(client, "/parts", **({"part_number": number, "name": "Pump seal", "unit_code": "ea"} | values))


def test_units_and_their_movement_lock(client, monkeypatch):
    rows = client.get(BASE + "/units").json()["units"]
    assert [(row["code"], row["label"], row["decimals"], row["sort_order"]) for row in rows] == [
        ("ea", "Each", 0, 10), ("pair", "Pair", 0, 20), ("set", "Set", 0, 30),
        ("box", "Box", 0, 40), ("m", "Metre", 2, 50), ("l", "Litre", 2, 60), ("kg", "Kilogram", 3, 70),
    ]
    for values in ({"code": "Bad"}, {"code": "123"}, {"code": "a" * 13}, {"label": " "},
                   {"label": "x" * 41}, {"decimals": 4}, {"decimals": 1.5}):
        assert client.post(BASE + "/units", json={"code": "roll", "label": "Roll"} | values).status_code == 400
    unit = post(client, "/units", code="roll", label=" Roll ", decimals=2, sort_order=80)
    assert unit["label"] == "Roll" and unit["active"] is True
    url = BASE + "/units/roll"
    assert client.post(BASE + "/units", json={"code": "roll", "label": "Roll"}).status_code == 409
    assert client.patch(url, json={"code": "new"}).status_code == 422
    assert client.delete(url).status_code == 405
    item = part(client, unit_code="roll")
    monkeypatch.setattr(catalog, "unit_has_movements", lambda db, code: code == "roll")
    assert client.patch(url, json={"decimals": 3}).status_code == 409
    assert client.patch(url, json={"decimals": 2, "active": False}).status_code == 200
    assert client.get(BASE + "/parts/" + item["id"]).json()["unit_label"] == "Roll"
    assert client.patch(BASE + "/parts/" + item["id"], json={"name": "Edited seal"}).status_code == 200
    assert client.patch(BASE + "/parts/" + item["id"], json={"unit_code": "roll"}).status_code == 400
    assert client.post(BASE + "/parts", json={"part_number": "NEW", "name": "New", "unit_code": "roll"}).status_code == 400


def test_parts_crud_rules_and_audit(client, monkeypatch):
    first = part(client, "  Seal  Kit  ", category=" ", manufacturer=" Fictional Works ")
    assert first["part_number"] == "Seal  Kit" and first["part_key"] == "SEAL KIT"
    assert first["category"] is None and first["manufacturer"] == "Fictional Works"
    assert first["unit_label"] == "Each" and first["decimals"] == 0
    assert first["id"].startswith("part_")
    url = BASE + "/parts/" + first["id"]
    assert client.get(url).json() == dict(first, equipment=[])
    assert client.post(BASE + "/parts", json={"part_number": "seal kit", "name": "Different", "unit_code": "ea"}).status_code == 409
    other = part(client, "Seal-2")
    assert client.patch(BASE + "/parts/" + other["id"], json={"part_number": "seal kit"}).status_code == 409
    fields = (("part_number", ""), ("part_number", "X" * 41), ("part_number", "A\tB"), ("part_number", "X\x7f"),
              ("name", " "), ("name", "X" * 121), ("description", "x" * 2001), ("manufacturer", "x" * 81),
              ("manufacturer_part_number", "x" * 61), ("category", "x" * 61), ("unit_code", "unknown"))
    for key, value in fields:
        assert client.patch(url, json={key: value}).status_code == 400
    assert client.patch(url, json={"part_key": "UNSAFE"}).status_code == 422
    update = client.patch(url, json={"part_number": "Kit-2", "unit_code": "m", "active": False})
    assert update.status_code == 200 and update.json()["unit_label"] == "Metre"
    monkeypatch.setattr(catalog, "part_has_movements", lambda db, identifier: identifier == first["id"])
    assert client.patch(url, json={"unit_code": "ea"}).status_code == 409
    assert client.delete(url).status_code == 409
    assert client.patch(url, json={"active": True}).status_code == 200
    assert client.delete(BASE + "/parts/" + other["id"]).status_code == 200
    assert client.get(BASE + "/parts/" + other["id"]).status_code == 404
    with client.app.state.SessionLocal() as db:
        audits = db.query(AuditLog).filter_by(entity_type="spares_part", entity_id=first["id"]).all()
        details = [loads(row.detail) for row in audits if row.action == "spares_part_updated"]
        assert any(detail["part_number"] == {"from": "Seal  Kit", "to": "Kit-2"}
                   and detail["unit_code"] == {"from": "ea", "to": "m"} for detail in details)
        assert db.query(AuditLog).filter_by(action="spares_part_deleted", entity_id=other["id"]).count() == 1


def test_part_filters_escape_sql_wildcards_and_page(client):
    part(client, "Z-30", name="Seal B", category="Pumps", manufacturer_part_number="MFG%30")
    part(client, "A-10", name="Housing", category="pumpS", manufacturer="Northbrook_Annex", unit_code="box", active=False)
    part(client, "B-20", name="Axial bearing", category="Bearings", manufacturer="Northbrook Annex")
    def search(**params):
        data = client.get(BASE + "/parts", params=params).json()
        return [row["part_number"] for row in data["items"]], data

    assert search(q="%")[0] == ["Z-30"]
    assert search(q="_")[0] == ["A-10"]
    assert search(q="BEARING")[0] == ["B-20"]
    assert search(q="a-10")[0] == ["A-10"]
    assert search(category="PUMPS")[0] == ["A-10", "Z-30"]
    assert search(category="pump")[0] == []
    assert search(unit="box", active="false")[0] == ["A-10"]
    assert search(active="true")[0] == ["B-20", "Z-30"]
    assert search(q="", active="", unit="", category="", page="", page_size="")[0] == ["A-10", "B-20", "Z-30"]
    items, data = search(page=2, page_size=2)
    assert items == ["Z-30"] and (data["page"], data["pages"], data["total"]) == (2, 2, 3)
    assert search(page_size=1000)[1]["page_size"] == 200


def location(client, name):
    site = client.post("/api/sites", json={"name": name, "areas": [{"name": "Pump House"}]}).json()
    return {"site_id": site["id"], "area_id": site["areas"][0]["id"]}


def test_storerooms_location_immutability_and_balance(client, monkeypatch):
    local = location(client, "Northbrook Works")
    other = location(client, "Northbrook Annex")
    row = post(client, "/storerooms", code=" pump-crib ", name=" Pump House crib ", **local)
    path = BASE + "/storerooms/" + row["id"]
    assert row["id"].startswith("sto_") and row["code"] == "PUMP-CRIB"
    assert client.post(BASE + "/storerooms", json={"code": "PUMP-CRIB", "name": "Duplicate"}).status_code == 409
    assert client.post(BASE + "/storerooms", json={"code": "PUMP CRIB", "name": "Invalid"}).status_code == 400
    assert client.patch(path, json={"code": "NEW"}).status_code == 422
    assert client.patch(path, json={"area_id": other["area_id"]}).status_code == 400
    assert client.patch(path, json={"site_id": None}).status_code == 400
    assert client.patch(path, json={**other, "note": " Spare shelf "}).json()["note"] == "Spare shelf"
    monkeypatch.setattr(catalog, "storeroom_has_balance", lambda db, identifier: identifier == row["id"])
    assert client.patch(path, json={"active": False}).status_code == 409
    monkeypatch.setattr(catalog, "storeroom_has_balance", lambda db, identifier: False)
    assert client.patch(path, json={"active": False}).json()["active"] is False
    assert client.get(BASE + "/storerooms?active=true").json()["storerooms"] == []
    assert client.get(BASE + "/storerooms?active=false").json()["storerooms"][0]["id"] == row["id"]
    assert client.get(BASE + "/storerooms?active=").json()["storerooms"][0]["id"] == row["id"]


def test_permissions_and_scoped_storerooms(settings):
    settings.role = "web"
    settings.auth_mode = "users"
    settings.bootstrap_admin_username = "admin"
    settings.bootstrap_admin_password = "northbrook-pass"
    assert MANIFEST.role_grants == {"supervisor": ("spares.read", "spares.issue", "spares.stock"),
                                    "technician": ("spares.read", "spares.issue")}
    with modules.use_modules(settings), browser(create_app(settings)) as client:
        def sign_in(name):
            client.headers.pop("Authorization", None)
            result = client.post("/api/auth/login", json={"username": name, "password": "northbrook-pass"})
            assert result.status_code == 200, result.text
            client.headers["Authorization"] = "Bearer " + result.json()["token"]

        assert client.get(BASE + "/parts").status_code == 401
        sign_in("admin")
        local = location(client, "Northbrook Works")
        remote = location(client, "Northbrook Annex")
        local_room = post(client, "/storerooms", code="PUMP", name="Pump crib", **local)["id"]
        outside_room = post(client, "/storerooms", code="ANNEX", name="Annex store", **remote)["id"]
        post(client, "/storerooms", code="MAIN", name="Main store")
        global_part = part(client)["id"]
        for name, role, place in (("local-admin", "admin", local), ("lead", "supervisor", {}),
                                  ("site-lead", "supervisor", local), ("tech", "technician", {}),
                                  ("viewer", "viewer", {})):
            result = client.post("/api/users", json={"username": name, "role": role, "password": "northbrook-pass",
                                                     **(place if name != "local-admin" else {})})
            assert result.status_code == 201, result.text
            if name == "local-admin":
                with client.app.state.SessionLocal.begin() as db:
                    member = db.get(User, result.json()["id"])
                    member.site_id, member.area_id = place["site_id"], place["area_id"]
        remote_stock = dict(part_id=global_part, storeroom_id=outside_room)
        local_stock = dict(part_id=global_part, storeroom_id=local_room)
        post(client, "/movements", **remote_stock, kind="receipt", quantity=9)
        part_payload = {"part_number": "NEW", "unit_code": "ea", "name": "Gasket"}
        for name, read, write in (("viewer", 403, 403), ("tech", 200, 403),
                                  ("site-lead", 200, 403), ("lead", 200, 201)):
            sign_in(name)
            for path in ("/stock", "/movements", "/settings", "/parts", "/parts/" + global_part, "/units", "/storerooms"):
                assert client.get(BASE + path).status_code == read
            allowed = name in ("site-lead", "lead")
            response = client.post(BASE + "/movements", json=local_stock | dict(kind="receipt", quantity=2))
            assert response.status_code == (201 if allowed else 403)
            response = client.put(BASE + "/stock/levels", json=local_stock | dict(minimum=3))
            assert response.status_code == (200 if allowed else 403)
            assert client.patch(BASE + "/settings", json={"negative_stock": "block"}).status_code == 403
            assert client.get(BASE + "/integrity").status_code == 403
            assert client.post(BASE + "/integrity/rebuild").status_code == 403
            if name == "site-lead":
                assert client.put(BASE + "/stock/levels", json=remote_stock | dict(minimum=1)).status_code == 404
                for source, destination in ((local_stock, outside_room), (remote_stock, local_room)):
                    transfer = dict(**source, kind="transfer", quantity=1, to_storeroom_id=destination)
                    assert client.post(BASE + "/movements", json=transfer).status_code == 404
                for endpoint in ("/stock", "/movements"):
                    assert client.get(BASE + endpoint).json()["total"] == 1
                assert client.get(BASE + "/parts").json()["items"][0]["on_hand_total"] == 2
                assert len(client.get(BASE + "/parts/" + global_part).json()["stock"]) == 1
            assert client.post(BASE + "/parts", json=part_payload).status_code == write
            assert client.post(BASE + "/units", json={"code": "roll", "label": "Roll"}).status_code == 403
            assert client.post(BASE + "/storerooms", json={"code": "TEST", "name": "Test"}).status_code == 403
            assert client.delete(BASE + "/parts/" + global_part).status_code == 403
        assert client.patch(BASE + "/parts/" + global_part, json={"name": "New name"}).status_code == 200
        sign_in("local-admin")
        assert client.get(BASE + "/integrity").status_code == 403
        assert client.patch(BASE + "/settings", json={"negative_stock": "block"}).status_code == 403
        assert [row["id"] for row in client.get(BASE + "/storerooms").json()["storerooms"]] == [local_room]
        assert client.patch(BASE + "/storerooms/" + local_room, json={"name": "Scoped crib"}).status_code == 200
        assert client.patch(BASE + "/storerooms/" + outside_room, json={"name": "Outside"}).status_code == 404
        assert client.patch(BASE + "/storerooms/" + local_room, json=remote).status_code == 403
        assert client.post(BASE + "/storerooms", json={"code": "TEST", "name": "Outside", **remote}).status_code == 403
        post(client, "/storerooms", code="TEST", name="Inside", **local)


def test_demo_catalog_is_repeatable_and_preserves_user_rows(client):
    custom = part(client, "USER-01")
    assert client.post("/api/demo").status_code == 200
    assert client.get(BASE + "/parts").json()["total"] == 15
    assert client.get(BASE + "/parts/part_demo_02").json()["part_number"] == "SEAL-P101"
    assert [row["code"] for row in client.get(BASE + "/storerooms").json()["storerooms"]] == ["MAIN", "PUMP-CRIB"]
    assert client.patch(BASE + "/parts/part_demo_02", json={"name": "Changed"}).status_code == 200
    # The core reset protects signed demo evidence. Replay the module hook in
    # the same catalog to verify the upsert independently of that guard.
    with client.app.state.SessionLocal.begin() as db:
        MANIFEST.seed_demo(modules.DemoContext(db, client.app.state.storage, "demo", None, ()))
    assert client.get(BASE + "/parts").json()["total"] == 15
    assert client.get(BASE + "/parts/part_demo_02").json()["name"] == "Mechanical seal kit for P-101"
    assert client.get(BASE + "/parts/" + custom["id"]).json() == dict(custom, equipment=[])


def test_catalog_migration_round_trip(database_url, settings):
    settings.database_url = database_url
    settings.role = "web"
    with modules.use_modules(settings):
        app = create_app(settings)
        cfg = alembic_config(database_url, settings=settings)
        assert set(ScriptDirectory.from_config(cfg).get_heads()) == HEADS | {"0019_work_order_type"}
        assert migration_revisions(app.state.engine, settings=settings) == (HEADS, HEADS)
        assert TABLES <= set(inspect(app.state.engine).get_table_names())
        with app.state.SessionLocal() as db:
            assert db.query(Unit).count() == 7
            assert db.get(Setting, "negative_stock").value == "allow"
        command.downgrade(cfg, "spares@base")
        assert not TABLES.intersection(inspect(app.state.engine).get_table_names())
        command.upgrade(cfg, "spares@head")
        assert TABLES <= set(inspect(app.state.engine).get_table_names())


def test_core_only_install_has_no_spares(settings):
    settings.role = "web"
    settings.modules.enabled = []
    with modules.use_modules(settings), browser(create_app(settings)) as client:
        assert not TABLES.intersection(inspect(client.app.state.engine).get_table_names())
        for endpoint in ("/parts", "/stock", "/movements", "/settings", "/integrity"):
            assert client.get(BASE + endpoint).status_code == 404
        assert client.get("/api/bootstrap").json()["modules"] == []
