import random
from concurrent.futures import ThreadPoolExecutor

import pytest

from logentra_server import modules
from logentra_server.modules.spares import MANIFEST
from logentra_server.modules.spares.models import StockLevel
from test_spares_catalog import BASE, client as client, part, post
from test_modules import database_url as database_url

MOVES = BASE + "/movements"
LEVELS = BASE + "/stock/levels"


@pytest.fixture
def pair(client):
    pid = part(client)["id"]
    a, b = [post(client, "/storerooms", code=name, name=name)["id"] for name in ("MAIN", "CRIB")]
    return dict(part_id=pid, storeroom_id=a), b


def test_movements(client, pair):
    ids, b = pair
    a = ids["storeroom_id"]
    receipt = dict(**ids, kind="receipt", quantity=5, reference="R1", note="Shelf", idempotency_key="r")
    first = post(client, "/movements", **receipt)
    transfer = dict(**ids, kind="transfer", quantity=2, to_storeroom_id=b, idempotency_key="t")
    assert client.post(MOVES, json=transfer | dict(to_storeroom_id=a)).status_code == 404
    moved = post(client, "/movements", **transfer)
    out, incoming = moved["movements"]
    assert out["quantity"] == -2 and incoming["quantity"] == 2
    assert out["transfer_id"] == incoming["transfer_id"]
    assert moved["balances"] == {a: 3, b: 2}
    count = dict(**ids, kind="count", quantity=1, idempotency_key="c")
    counted = post(client, "/movements", **count)
    assert counted["movements"][0]["quantity"] == -2
    assert post(client, "/movements", **ids, kind="count", quantity=1)["unchanged"]
    assert post(client, "/movements", **ids, kind="adjustment", quantity=-2, reason="loss")["negative"]
    for body, original in [(receipt, first), (transfer, moved), (count, counted)]:
        replay = client.post(MOVES, json=body)
        assert replay.status_code == 200 and replay.json() == original
        assert client.post(MOVES, json=body | dict(quantity=8)).status_code == 409
    rows = client.get(MOVES, params={"from": "2000-01-01", "to": "2099-01-01"}).json()["items"]
    assert [r["balance_after"] for r in rows] == [-1, 1, 2, 3, 5]
    assert client.get(MOVES, params=ids | dict(kind="receipt")).json()["total"] == 1
    assert client.get(MOVES + "?from=bad").status_code == 400
    assert client.delete(MOVES + "/" + str(out["id"])).status_code == 404


def test_precision_levels_and_catalog(client, pair):
    ids, b = pair
    for bad in (True, False, "NaN", "Infinity", "1e2", "1.0000", 0, -1, 1000001, 1.2):
        assert client.post(MOVES, json=ids | dict(kind="receipt", quantity=bad)).status_code == 400
    assert client.post(MOVES, json=ids | dict(kind="adjustment", quantity=1)).status_code == 400
    assert client.post(MOVES, json=ids | dict(kind="issue", quantity=1)).status_code == 422
    assert client.put(LEVELS, json=ids | dict(minimum=0)).json()["below_minimum"] is False
    assert client.put(LEVELS, json=ids | dict(minimum=2, reorder_quantity=4)).json()["below_minimum"]
    assert client.get(MOVES).json()["total"] == 0
    assert client.get(BASE + "/parts?below_minimum=true").json()["total"] == 1
    post(client, "/movements", **ids, kind="receipt", quantity=2)
    assert client.get(BASE + "/stock?q=seal&below_minimum=true").json()["total"] == 0
    assert client.put(LEVELS, json=ids | dict(minimum=None)).json()["reorder_quantity"] == 4
    path = BASE + "/parts/" + ids["part_id"]
    assert client.get(path).json()["stock"][0]["on_hand"] == 2
    assert client.delete(path).status_code == 409
    assert client.patch(path, json={"unit_code": "m"}).status_code == 409
    assert client.patch(BASE + "/units/ea", json={"decimals": 1}).status_code == 409
    room = BASE + "/storerooms/" + ids["storeroom_id"]
    assert client.patch(room, json={"active": False}).status_code == 409
    client.patch(path, json={"active": False})
    for body in (
        dict(kind="receipt"),
        dict(kind="transfer", to_storeroom_id=b),
        dict(kind="count"),
        dict(kind="adjustment", reason="damage"),
    ):
        assert client.post(MOVES, json=ids | body | dict(quantity=1)).status_code == 409
    post(client, "/movements", **ids, kind="adjustment", reason="correction", quantity=-2)
    assert client.patch(room, json={"active": False}).status_code == 200
    sheet = part(client, "SHEET", unit_code="m")
    payload = dict(part_id=sheet["id"], storeroom_id=b, kind="receipt", quantity="1.25")
    assert post(client, "/movements", **payload)["balances"][b] == 1.25
    assert client.post(MOVES, json=payload | dict(quantity="1.251")).status_code == 400
    assert (
        client.post(
            MOVES, json=payload | dict(kind="transfer", to_storeroom_id=ids["storeroom_id"])
        ).status_code
        == 409
    )
    assert client.get(BASE + "/stock?storeroom_id=" + b).json()["items"][0]["on_hand"] == 1.25


def test_concurrent_transactions(settings, database_url):
    from logentra_server.app import create_app
    from test_modules import browser

    settings.database_url = database_url
    settings.role = "web"
    with modules.use_modules(settings), browser(create_app(settings)) as api:
        ids = dict(part_id=part(api)["id"], storeroom_id=post(api, "/storerooms", code="A", name="A")["id"])
        b = post(api, "/storerooms", code="B", name="B")["id"]
        assert api.patch(BASE + "/settings", json=dict(negative_stock="block")).status_code == 200
        assert api.get(BASE + "/settings").json()["negative_stock"] == "block"
        with ThreadPoolExecutor(2) as pool:

            def race(body):
                return sorted(pool.map(lambda _: api.post(MOVES, json=body).status_code, range(2)))

            assert race(ids | dict(kind="receipt", quantity=1, idempotency_key="same")) == [200, 201]
            assert race(ids | dict(kind="transfer", to_storeroom_id=b, quantity=1)) == [201, 409]
        refused = api.post(MOVES, json=ids | dict(kind="adjustment", quantity=-1, reason="loss"))
        assert refused.status_code == 409 and "Available quantity: 0" in refused.text
        assert api.get(MOVES).json()["total"] == 3
        assert api.get(BASE + "/integrity").json()["ok"]


def test_integrity(client, pair):
    ids, b = pair
    rng = random.Random(42)
    for _ in range(25):
        body = rng.choice(
            [
                dict(kind="receipt", quantity=2),
                dict(kind="transfer", to_storeroom_id=b, quantity=1),
                dict(kind="count", quantity=rng.randrange(10)),
                dict(kind="adjustment", reason="loss", quantity=-1),
            ]
        )
        post(client, "/movements", **ids, **body)
    url = BASE + "/integrity"
    assert client.get(url).json()["ok"]
    before = client.get(MOVES).json()
    with client.app.state.SessionLocal.begin() as db:
        db.query(StockLevel).filter_by(**ids).update({"on_hand_milli": 999999})
    assert not client.get(url).json()["ok"]
    assert client.post(url + "/rebuild").json()["repaired"] == 1
    assert client.get(url).json()["ok"]
    assert client.get(MOVES).json() == before


def test_demo_stock(client):
    assert client.post("/api/demo").status_code == 200
    assert client.get(BASE + "/stock?below_minimum=true").json()["total"] == 2
    assert client.get(MOVES).json()["total"] == 17
    for pid in (part(client)["id"], "part_demo_01"):
        post(client, "/movements", part_id=pid, storeroom_id="sto_demo_crib", kind="receipt", quantity=1)
    with client.app.state.SessionLocal.begin() as db:
        MANIFEST.seed_demo(modules.DemoContext(db, client.app.state.storage, "demo", None, ()))
    assert client.get(MOVES).json()["total"] == 19
    assert client.get(MOVES + "?kind=receipt").json()["total"] == 2
    assert client.get(BASE + "/integrity").json()["ok"]
