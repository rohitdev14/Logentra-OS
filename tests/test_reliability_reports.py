import csv
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import event

from logentra_server import modules
from logentra_server.app import create_app
from logentra_server.models import Equipment, WorkOrder
from logentra_server.modules.reliability import failures, reports
from logentra_server.modules.reliability.models import Dimension, Failure, FailureCode

from test_modules import browser
from test_reliability_codes import BASE, create as code
from test_reliability_failures import order, paths


PERIOD = {"from": "2026-01-01", "to": "2026-01-31"}
CLOCK = datetime(2026, 2, 1, 12, tzinfo=timezone.utc)
REPORTS = ("metrics", "pareto", "failures", "metrics.csv", "failures.csv")


@pytest.fixture
def client(settings, monkeypatch):
    settings.role = "web"
    monkeypatch.setattr(reports, "now", lambda: CLOCK)
    with modules.use_modules(settings), browser(create_app(settings)) as client:
        assert client.patch(BASE + "/settings", json={"tracking_start": "2026-01-01T00:00:00Z"}).status_code == 200
        yield client


def get(client, name, **params):
    response = client.get(f"{BASE}/{name}", params=PERIOD | params)
    assert response.status_code == 200, response.text
    return response


def historic(client, machine):
    with client.app.state.SessionLocal() as db:
        db.get(Equipment, machine).created_at = "2025-12-01"
        db.commit()


def add_rows(client, machine, first, count):
    with client.app.state.SessionLocal() as db:
        for number in range(first, first + count):
            identifier = f"wo_fixture_{number}"
            timestamp = (CLOCK - timedelta(days=10, hours=number)).isoformat()
            db.add(WorkOrder(id=identifier, title="P-101 report fixture", equipment_id=machine,
                             work_type="corrective", status="open", created_at=timestamp, updated_at=timestamp))
            db.flush()
            db.add(Failure(work_order_id=identifier, is_failure=1, kind="failure",
                           failed_at=timestamp, note="Private fictional repair note", created_at=timestamp, updated_at=timestamp))
        db.commit()


def test_period_groups_paging_and_constant_query_count(client):
    default = client.get(BASE + "/metrics").json()["period"]
    assert (date.fromisoformat(default["to"]) - date.fromisoformat(default["from"])).days == 364
    for invalid in ({"from": "2026-02-02"}, {"from": "bad"}, {"from": "2000-01-01"}):
        assert client.get(BASE + "/metrics", params=PERIOD | invalid).status_code == 400
    machine = order(client)["equipment_id"]
    historic(client, machine)
    add_rows(client, machine, 0, 5)
    engine = client.app.state.SessionLocal.kw["bind"]

    def calls():
        statements = []

        def record(*args):
            statements.append(args[2])

        event.listen(engine, "before_cursor_execute", record)
        try:
            counts = {}
            for path in REPORTS:
                statements.clear()
                get(client, path)
                counts[path] = len(statements)
            return counts
        finally:
            event.remove(engine, "before_cursor_execute", record)

    first = calls()
    add_rows(client, machine, 5, 45)
    assert calls() == first
    for group in ("equipment", "category", "area", "site", "month"):
        data = get(client, "metrics", group_by=group, category="pUmP").json()
        assert data["groups"][0]["failures"] == data["total"]["failures"] == 50
    result = get(client, "failures", page=2, page_size=2).json()
    assert result["total"] == 50
    assert [row["work_order_id"] for row in result["items"]] == ["wo_fixture_2", "wo_fixture_3"]
    assert get(client, "metrics", category="pum").json()["groups"] == []


def test_pareto_counters_and_safe_site_local_csv(client, monkeypatch):
    site_response = client.post("/api/sites", json={"name": "Northbrook Works", "timezone": "America/New_York"})
    assert site_response.status_code == 201, site_response.text
    site = site_response.json()["id"]
    machine = client.post("/api/equipment", json={"values": {"fld_tag": "=P-101"}, "site_id": site}).json()["id"]
    historic(client, machine)
    leak = code(client, "LEAK", label="@Seal leak")
    noise = code(client, "NOISE")
    for index, problem in enumerate((leak, leak, noise, None)):
        created = order(client, equipment=machine)
        timestamp = f"2026-01-{10 + index}T15:00:00Z"
        restore = f"2026-01-{10 + index}T{'22' if index == 2 else '16'}:00:00Z"
        response = client.put(paths(created)[1], json={
            "is_failure": True, "failed_at": timestamp, "restored_at": restore,
            "codes": {"problem": problem["id"]} if problem else {}, "note": "Private fictional repair note",
        })
        assert response.status_code == 200, response.text
    unanswered = order(client, equipment=machine, status="done")
    unlinked = order(client, equipment=False)
    invalid = order(client, equipment=machine)
    with client.app.state.SessionLocal() as db:
        day = "2026-01-14T12:00:00Z"
        for item in (unanswered, unlinked):
            db.get(WorkOrder, item["id"]).created_at = day
        db.add(Failure(work_order_id=invalid["id"], is_failure=1, kind="failure",
                       failed_at=day, restored_at="2026-01-13T12:00:00Z", created_at=day, updated_at=day))
        db.add(Dimension(key="impact", label="Impact", sort_order=9, required=0, active=1, updated_at=day))
        db.commit()
    assert [row["code"] for row in get(client, "pareto").json()["items"]] == ["LEAK", "NOISE", "uncoded"]
    assert get(client, "pareto", by="downtime").json()["items"][0]["code"] == "NOISE"
    expected = {"unanswered": 1, "uncoded": 1, "invalid": 1, "unlinked": 1}
    for name in ("metrics", "pareto", "failures"):
        assert get(client, name).json()["counters"] == expected
    response = get(client, "failures.csv")
    assert response.content.startswith(b"\xef\xbb\xbf")
    assert "attachment" in response.headers["Content-Disposition"]
    rows = list(csv.DictReader(response.content.decode("utf-8-sig").splitlines()))
    assert rows[-1]["equipment_tag"] == "'=P-101"
    assert rows[-1]["problem_label"] == "'@Seal leak"
    assert rows[-1]["failed_at_local"] == "2026-01-10 10:00"
    assert rows[-1]["restored_at_local"] == "2026-01-10 11:00"
    assert rows[-1]["impact_code"] == rows[-1]["impact_label"] == ""
    assert "Private fictional repair note" not in response.text
    monkeypatch.setattr(reports, "EXPORT_LIMIT", 2)
    assert get(client, "failures.csv").headers["X-Logentra-Truncated"] == "1"
    assert len(get(client, "failures.csv").text.splitlines()) == 3


def test_reports_count_records_independent_of_publishing(client, monkeypatch):
    machine = order(client)["equipment_id"]
    historic(client, machine)
    first = order(client, equipment=machine)
    _, url = paths(first)
    changes = {"is_failure": True, "failed_at": "2026-01-05T10:00:00Z", "restored_at": "2026-01-05T12:00:00Z"}
    seen = []

    class Bus:
        def publish(self, db, event):
            seen.append(event)

    monkeypatch.setattr(failures, "get_bus", Bus)
    assert client.put(url, json=changes).status_code == 200
    expected = get(client, "metrics").json()
    assert expected["total"]["failures"] == 1
    assert client.put(url, json={"is_failure": False}).status_code == 200
    assert client.put(url, json=changes).status_code == 200
    assert len(seen) == 2
    assert get(client, "metrics").json() == expected
    monkeypatch.setattr(Bus, "publish", lambda *_args: None)
    assert client.put(url, json={"is_failure": False}).status_code == 200
    assert client.put(url, json=changes).status_code == 200
    assert get(client, "metrics").json() == expected


def test_scope_excludes_historical_cross_site_link(settings, monkeypatch):
    from logentra_server.models import Reading

    settings.role = "web"
    settings.auth_mode = "users"
    settings.bootstrap_admin_username = "admin"
    settings.bootstrap_admin_password = "northbrook-pass"
    monkeypatch.setattr(reports, "now", lambda: CLOCK)
    with modules.use_modules(settings), browser(create_app(settings)) as client:
        def sign_in(name):
            client.headers.pop("Authorization", None)
            response = client.post("/api/auth/login", json={"username": name, "password": "northbrook-pass"})
            assert response.status_code == 200, response.text
            client.headers["Authorization"] = "Bearer " + response.json()["token"]

        sign_in("admin")
        assert client.patch(BASE + "/settings", json={"tracking_start": "2026-01-01T00:00:00Z"}).status_code == 200
        site = client.post("/api/sites", json={"name": "Northbrook Works"}).json()["id"]
        remote = client.post("/api/sites", json={"name": "Northbrook Annex"}).json()["id"]
        local_asset = client.post("/api/equipment", json={"values": {"fld_tag": "P-101"}, "site_id": site}).json()["id"]
        remote_asset = client.post("/api/equipment", json={"values": {"fld_tag": "P-102"}, "site_id": remote}).json()["id"]
        for machine in (local_asset, remote_asset):
            historic(client, machine)
        add_rows(client, local_asset, 0, 2)
        add_rows(client, remote_asset, 2, 1)
        stamp = "2026-01-04T12:00:00"
        with client.app.state.SessionLocal() as db:
            db.add(Reading(id="historical-reading", entry_id="historical-entry", equipment_id=remote_asset,
                           parameter_key="pressure", ts=stamp, value=1, created_at=stamp))
            db.flush()
            db.get(WorkOrder, "wo_fixture_0").site_id = site
            db.get(WorkOrder, "wo_fixture_1").site_id = site
            db.get(WorkOrder, "wo_fixture_1").linked_reading_id = "historical-reading"
            db.get(WorkOrder, "wo_fixture_2").site_id = remote
            db.commit()
        response = client.post("/api/users", json={"username": "northbrook-lead", "password": "northbrook-pass",
                                                   "role": "supervisor", "site_id": site})
        assert response.status_code == 201, response.text
        assert get(client, "metrics").json()["total"]["failures"] == 3
        sign_in("northbrook-lead")
        assert get(client, "metrics").json()["total"]["failures"] == 1
        assert get(client, "failures").json()["items"][0]["work_order_id"] == "wo_fixture_0"
        assert get(client, "metrics", equipment_id=remote_asset).json()["groups"] == []
        assert get(client, "failures", site_id=remote).json()["items"] == []


def test_exact_date_limit_and_pareto_cap(client):
    first = date(2016, 1, 1)
    for span, status in ((3660, 200), (3661, 400)):
        last = first + timedelta(days=span - 1)
        response = client.get(BASE + "/metrics", params={"from": first.isoformat(), "to": last.isoformat()})
        assert response.status_code == status
    assert client.get(BASE + "/pareto", params={"dimension": "unknown"}).status_code == 400
    assert client.get(BASE + "/pareto", params={"dimension": ""}).status_code == 400
    machine = order(client)["equipment_id"]
    historic(client, machine)
    add_rows(client, machine, 0, 23)
    codes = [code(client, f"F{index:02}") for index in range(22)]
    with client.app.state.SessionLocal.begin() as db:
        db.add_all(FailureCode(work_order_id=f"wo_fixture_{index}", dimension_key="problem", code_id=item["id"])
                   for index, item in enumerate(codes))
    result = get(client, "pareto").json()["items"]
    assert len(result) == 21
    assert [row["code"] for row in result] == [f"F{index:02}" for index in range(20)] + ["uncoded"]
