from datetime import datetime

import pytest
from sqlalchemy import inspect

from logentra_server import modules
from logentra_server.app import create_app
from logentra_server.models import AuditLog
from logentra_server.modules.reliability.models import Dimension, Setting
from logentra_server.utils import utcnow_iso

from test_modules import browser, database_url as database_url

BASE = "/api/reliability"
EXPECTED = {
    "problem": "MECHANICAL LEAK VIBRATION NOISE SEIZED PROCESS BLOCKAGE LOW_FLOW OVERHEAT ELECTRICAL NO_START ELEC_FAULT SENSOR",
    "cause": "WEAR_CONDITION WEAR CORROSION CONTAMINATION INSTALL_USE INSTALL MISALIGN OPERATOR LUBE POWER UNKNOWN",
    "remedy": "ADJUSTED CLEANED LUBRICATED REPAIRED REPLACED_PART REPLACED_UNIT RESTARTED NO_FAULT",
}


@pytest.fixture
def library(settings):
    settings.role = "web"
    with modules.use_modules(settings), browser(create_app(settings)) as client:
        yield client


def create(client, code, **values):
    response = client.post(BASE + "/codes", json={"dimension_key": "problem", "code": code,
                                                "label": "Pump House", **values})
    assert response.status_code == 201, response.text
    return response.json()


def codes(client, **params):
    return client.get(BASE + "/codes", params=params).json()["codes"]


def test_dimensions_and_codes_crud_and_audit(library):
    dimensions = library.get(BASE + "/dimensions").json()["dimensions"]
    assert [(row["key"], row["required"]) for row in dimensions] == [("problem", True), ("cause", False), ("remedy", False)]
    path = BASE + "/dimensions/problem"
    changed = library.patch(path, json={"label": " Problem type ", "required": False,
                                        "active": False, "sort_order": 4}).json()
    assert (changed["label"], changed["required"], changed["active"], changed["sort_order"]) == (
        "Problem type", False, False, 4,
    )
    assert library.patch(path, json={"key": "renamed"}).status_code == 422
    assert library.patch(BASE + "/dimensions/missing", json={"label": "Pump House"}).status_code == 404
    with library.app.state.SessionLocal.begin() as db:
        db.add(Dimension(key="context", label="Context", required=0, active=1, sort_order=5, updated_at=utcnow_iso()))
    extra = create(library, "test", dimension_key="context")
    assert codes(library, dimension="context") == [extra]
    row = create(library, " leak ", label=" Check seal ")
    assert row["code"] == "LEAK" and row["label"] == "Check seal"
    assert library.post(BASE + "/codes", json={"dimension_key": "problem", "code": "LEAK", "label": "Seal"}).status_code == 409
    assert create(library, "leak", dimension_key="remedy")["code"] == "LEAK"
    for body in ({"code": "1INVALID", "label": "Seal"}, {"code": "VALID", "label": "a" * 81}):
        assert library.post(BASE + "/codes", json={"dimension_key": "problem", **body}).status_code == 400
    path = BASE + "/codes/" + row["id"]
    for body in ({"code": "NEW"}, {"dimension_key": "remedy"}):
        assert library.patch(path, json=body).status_code == 422
    changed = library.patch(path, json={"active": False, "equipment_category": " ", "label": "Seal leak"}).json()
    assert not changed["active"] and not changed["selectable"] and changed["equipment_category"] is None
    assert library.delete(path).status_code == 200
    with library.app.state.SessionLocal() as db:
        actions = {row.action for row in db.query(AuditLog)}
        assert {"reliability_dimension_updated", "reliability_code_created", "reliability_code_updated",
                "reliability_code_deleted"} <= actions


def test_grouping_filters_and_ordering(library):
    group = create(library, "GROUP", sort_order=4)
    child = create(library, "CHILD", parent_id=group["id"], equipment_category="PÜMP")
    generic = create(library, "GENERIC", sort_order=2)
    other = create(library, "OTHER", dimension_key="cause")
    assert create(library, "LATER")["sort_order"] == 5
    assert {row["code"] for row in codes(library, category="pümp", dimension="problem")} == {
        "GROUP", "CHILD", "GENERIC", "LATER",
    }
    assert {row["code"] for row in codes(library, category="motor", dimension="problem")} == {"GROUP", "GENERIC", "LATER"}
    assert codes(library, category="", dimension="", active="") == codes(library)
    filtered = codes(library, dimension="problem")
    assert [row["sort_order"] for row in filtered] == sorted(row["sort_order"] for row in filtered)
    by_code = {row["code"]: row for row in filtered}
    assert by_code["GROUP"]["children"] == 1 and not by_code["GROUP"]["selectable"]
    assert by_code["CHILD"]["selectable"]
    path = BASE + "/codes"
    for parent_id in (child["id"], other["id"], "missing"):
        assert library.post(path, json={"dimension_key": "problem", "code": "NEST", "label": "Seal",
                                        "parent_id": parent_id}).status_code == 400
    group_path = path + "/" + group["id"]
    assert library.patch(group_path, json={"parent_id": generic["id"]}).status_code == 400
    assert library.delete(group_path).status_code == 409
    assert library.patch(group_path, json={"active": False}).status_code == 200
    assert not next(row for row in codes(library) if row["id"] == child["id"])["selectable"]
    assert [row["id"] for row in codes(library, active="false")] == [group["id"]]


def test_starter_idempotency_and_demo(library):
    assert codes(library) == []
    size = sum(len(value.split()) for value in EXPECTED.values())
    path = BASE + "/codes/starter"
    assert library.post(path).json() == {"created": size, "skipped": 0}
    for dimension, expected in EXPECTED.items():
        assert {row["code"] for row in codes(library, dimension=dimension)} == set(expected.split())
        assert all(row["equipment_category"] is None for row in codes(library, dimension=dimension))
    leak = next(row for row in codes(library) if row["code"] == "LEAK")
    assert library.patch(BASE + "/codes/" + leak["id"], json={"active": False, "label": "Seal leak"}).status_code == 200
    assert library.post(path).json() == {"created": 0, "skipped": size}
    saved = next(row for row in codes(library) if row["id"] == leak["id"])
    assert not saved["active"] and saved["label"] == "Seal leak"
    with library.app.state.SessionLocal() as db:
        assert db.query(AuditLog).filter_by(action="reliability_starter_loaded").count() == 2


def test_library_permissions_and_scope(settings):
    settings.role = "web"
    settings.auth_mode = "users"
    settings.bootstrap_admin_username = "admin"
    settings.bootstrap_admin_password = "northbrook-pass"
    with modules.use_modules(settings), browser(create_app(settings)) as client:
        def sign_in(name):
            client.headers.pop("Authorization", None)
            response = client.post("/api/auth/login", json={"username": name, "password": "northbrook-pass"})
            assert response.status_code == 200, response.text
            client.headers["Authorization"] = "Bearer " + response.json()["token"]

        assert client.get(BASE + "/dimensions").status_code == 401
        sign_in("admin")
        site = client.post("/api/sites", json={"name": "Northbrook Works"}).json()["id"]
        for name, role, location in (("viewer", "viewer", None), ("lead", "supervisor", None),
                                      ("operator", "technician", None), ("scoped", "supervisor", site)):
            assert client.post("/api/users", json={"username": name, "password": "northbrook-pass",
                                                   "role": role, "site_id": location}).status_code == 201
        assert client.post(BASE + "/codes/starter").status_code == 200
        for name in ("viewer", "lead", "operator", "scoped"):
            sign_in(name)
            assert client.get(BASE + "/codes").status_code == (403 if name == "viewer" else 200)
            assert client.post(BASE + "/codes/starter").status_code == 403
            if name != "viewer":
                permissions = client.get("/api/auth/me").json()["permissions"]
                assert "reliability.record" in permissions
                assert "reliability.manage" not in permissions


def test_migration_and_disabled_module(database_url, settings):
    from alembic import command
    from logentra_server.database import alembic_config

    settings.database_url = database_url
    settings.role = "web"
    settings.modules.enabled = ["reliability"]
    with modules.use_modules(settings):
        app = create_app(settings)
        config = alembic_config(database_url, settings=settings)
        with app.state.SessionLocal() as db:
            assert db.query(Dimension).count() == 3
            assert db.get(Setting, "require_at").value == "off"
            stamp = db.get(Setting, "tracking_start").value
            assert stamp.endswith("Z") and datetime.fromisoformat(stamp).utcoffset().total_seconds() == 0
        command.downgrade(config, "reliability@base")
        assert not {"rel_dimensions", "rel_codes", "rel_settings"}.intersection(inspect(app.state.engine).get_table_names())
    settings.modules.enabled = []
    with modules.use_modules(settings), browser(create_app(settings)) as client:
        assert client.get(BASE + "/codes").status_code == 404
        assert client.get("/api/bootstrap").json()["modules"] == []
