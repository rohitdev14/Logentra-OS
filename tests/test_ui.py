"""Headless UI smoke test against a live server (skipped if PLAYWRIGHT_SKIP=1)."""
from __future__ import annotations

import csv
import os
import re
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SHOT = ROOT / "screenshots"
SHOT.mkdir(exist_ok=True)

pytestmark = pytest.mark.timeout(90) if False else pytest.mark.filterwarnings("ignore::DeprecationWarning")


def _start_server(db_path: Path, port: int, **overrides):
    from logentra_server.app import create_app
    from logentra_server.config import Settings

    settings = Settings(database_url=f"sqlite:///{db_path}", attachments_dir=db_path.parent / "attachments",
                        open_browser=False, host="127.0.0.1", port=port, **overrides)
    app = create_app(settings)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    return server


@pytest.fixture(scope="module")
def live_url(tmp_path_factory):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")
    tmp = tmp_path_factory.mktemp("ui")
    port = int(os.environ.get("LOGENTRA_TEST_PORT") or os.environ.get("LOGBOOK_TEST_PORT", "8799"))
    server = _start_server(tmp / "ui.db", port)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True


def test_ui_smoke_and_swagger_screenshot(live_url):
    from playwright.sync_api import sync_playwright

    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True, args=["--disable-gpu"])
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)
        page.on("response", lambda res: print("HTTP", res.status, res.url) if res.status >= 400 else None)
        page.on("dialog", lambda d: d.accept())

        docs_img = SHOT / "docs"
        docs_img.mkdir(parents=True, exist_ok=True)

        def hide_toast():
            page.evaluate("() => { const t=document.getElementById('toast'); if(t) t.style.display='none'; }")

        def set_theme(theme):
            page.evaluate(
                """(t) => { localStorage.setItem('logentra.theme', t); document.documentElement.setAttribute('data-theme', t); if (window.LogbookTheme) LogbookTheme.apply(t); }""",
                theme,
            )
            page.wait_for_timeout(150)

        def shot(name):
            hide_toast()
            dest = SHOT / name
            page.screenshot(path=str(dest), full_page=False, clip={"x": 0, "y": 0, "width": 1440, "height": 900})
            return dest

        page.goto(live_url + "/", wait_until="domcontentloaded")
        page.wait_for_selector("#view")
        page.wait_for_function("() => window.Logbook && window.LogbookAPI")
        page.get_by_role("button", name="Load fictional demo").click()
        page.wait_for_function(
            "() => window.Logbook && window.Logbook.getState && window.Logbook.getState().equipment.length > 0",
            timeout=20000,
        )
        page.wait_for_timeout(400)
        hide_toast()
        assert page.get_by_role("heading", name="Dashboard").is_visible()
        assert page.get_by_text("Northbrook Works").count() > 0
        badge = page.locator("#api-badge").inner_text()
        assert "connect" in badge.lower() or "sqlite" in badge.lower()

        # Theme toggle: click, persist in localStorage, survive reload
        initial = page.evaluate("() => document.documentElement.getAttribute('data-theme')")
        assert initial in ("light", "dark")
        page.locator("#theme-toggle").click()
        page.wait_for_timeout(200)
        toggled = page.evaluate("() => document.documentElement.getAttribute('data-theme')")
        assert toggled in ("light", "dark") and toggled != initial
        stored = page.evaluate("() => localStorage.getItem('logentra.theme') || localStorage.getItem('logbook.theme')")
        assert stored == toggled
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("#view")
        page.wait_for_function("() => window.Logbook && window.LogbookAPI")
        page.wait_for_timeout(400)
        assert page.evaluate("() => document.documentElement.getAttribute('data-theme')") == toggled
        # switch back so the first themed shots start from a known state
        set_theme("light")
        page.wait_for_function("() => window.Logbook && window.Logbook.getState && window.Logbook.getState().equipment.length")
        hide_toast()

        async_goto = """(view, extra) => {
          const p = Logbook.goto(view, extra || {});
          return p && p.then ? p : Promise.resolve();
        }"""

        def capture_suite(theme):
            set_theme(theme)
            page.evaluate(async_goto, "dashboard")
            page.wait_for_timeout(500)
            hide_toast()
            assert page.get_by_role("heading", name="Dashboard").is_visible()
            shot("01-dashboard.png" if theme == "light" else "01-dashboard-dark.png")
            page.screenshot(path=str(docs_img / f"dashboard-{theme}.png"), full_page=False, clip={"x":0,"y":0,"width":1440,"height":900})

            page.evaluate(async_goto, "equipment")
            page.wait_for_selector("h2")
            page.wait_for_timeout(300)
            hide_toast()
            assert page.get_by_role("heading", name="Equipment").is_visible()
            page.screenshot(path=str(docs_img / f"equipment-{theme}.png"), full_page=False, clip={"x":0,"y":0,"width":1440,"height":900})

            page.evaluate("""() => Logbook.goto('trends', { logEq: 'eq_p101', trendParam: 'vibration', from: '', to: '' })""")
            page.wait_for_selector("#chart svg")
            page.wait_for_timeout(300)
            hide_toast()
            shot("02-trends.png" if theme == "light" else "02-trends-dark.png")
            page.screenshot(path=str(docs_img / f"trends-{theme}.png"), full_page=False, clip={"x":0,"y":0,"width":1440,"height":900})

            page.evaluate(async_goto, "workorders")
            page.wait_for_selector("h2")
            page.wait_for_timeout(400)
            hide_toast()
            assert page.get_by_role("heading", name="Work orders").is_visible()
            shot("04-work-orders.png" if theme == "light" else "04-work-orders-dark.png")
            page.screenshot(path=str(docs_img / f"work-orders-{theme}.png"), full_page=False, clip={"x":0,"y":0,"width":1440,"height":900})

            page.evaluate(async_goto, "approvals")
            page.wait_for_selector("h2")
            page.wait_for_timeout(400)
            # open the in-review demo document
            opened = page.locator("button[data-act='doc-open']").first
            if opened.count() > 0:
                opened.click()
                page.wait_for_timeout(700)
            hide_toast()
            page.screenshot(path=str(docs_img / f"approvals-{theme}.png"), full_page=False, clip={"x":0,"y":0,"width":1440,"height":900})

        capture_suite("light")
        capture_suite("dark")
        # stable aliases used in the README
        import shutil
        shutil.copyfile(docs_img / "dashboard-light.png", docs_img / "dashboard.png")
        shutil.copyfile(docs_img / "trends-light.png", docs_img / "trends.png")
        shutil.copyfile(docs_img / "work-orders-light.png", docs_img / "work-orders.png")
        shutil.copyfile(docs_img / "approvals-light.png", docs_img / "approvals.png")
        shutil.copyfile(docs_img / "equipment-light.png", docs_img / "equipment.png")

        page.evaluate("""async () => {
          await LogbookAPI.createUser({ username: "maya", password: "mayapass1", display_name: "Maya Chen", role: "supervisor" });
          await LogbookAPI.createUser({ username: "tom", password: "tompass12", display_name: "Tom Okonkwo", role: "technician" });
          await Logbook.goto('users');
        }""")
        page.wait_for_timeout(800)
        page.wait_for_selector("h2")
        hide_toast()
        assert page.get_by_role("heading", name="Users and roles").is_visible()
        page.screenshot(path=str(SHOT / "05-users.png"), full_page=False, clip={"x":0,"y":0,"width":1440,"height":900})
        page.screenshot(path=str(docs_img / "users.png"), full_page=False, clip={"x":0,"y":0,"width":1440,"height":900})

        page.goto(live_url + "/docs", wait_until="domcontentloaded")
        page.wait_for_selector("#swagger-ui, .swagger-ui, .information-container, h2", timeout=15000)
        page.wait_for_timeout(600)
        page.screenshot(path=str(SHOT / "03-swagger.png"), full_page=True)
        page.screenshot(path=str(docs_img / "api-docs.png"), full_page=True)

        browser.close()

    real = [e for e in errors if "favicon" not in e.lower()
            and "swagger" not in e.lower()
            and "failed to load resource" not in e.lower()]
    assert real == [], real
    for name in ("01-dashboard.png", "02-trends.png", "03-swagger.png", "04-work-orders.png", "05-users.png"):
        assert (SHOT / name).is_file(), name
    img = ROOT / "docs" / "images"
    for name in (
        "dashboard-light.png", "dashboard-dark.png",
        "approvals-light.png", "approvals-dark.png",
        "work-orders-light.png", "work-orders-dark.png",
        "trends-light.png", "trends-dark.png",
        "equipment-light.png", "equipment-dark.png",
    ):
        assert (img / name).is_file(), name


def test_login_screenshot(tmp_path):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")
    from playwright.sync_api import sync_playwright
    from logentra_server.app import create_app
    from logentra_server.config import Settings
    import uvicorn

    port = int(os.environ.get("LOGENTRA_TEST_PORT_LOGIN") or os.environ.get("LOGBOOK_TEST_PORT_LOGIN", "8801"))
    settings = Settings(
        database_url=f"sqlite:///{tmp_path}/login.db",
        open_browser=False, host="127.0.0.1", port=port,
        auth_mode="users",
        bootstrap_admin_username="admin",
        bootstrap_admin_password="adminpass1",
    )
    app = create_app(settings)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True, args=["--disable-gpu"])
            page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
            page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")
            page.wait_for_selector("#login-gate:not([hidden]), #login-form", timeout=10000)
            page.wait_for_timeout(400)
            login_png = SHOT / "06-login.png"
            page.screenshot(path=str(login_png), full_page=True)
            page.screenshot(path=str(SHOT / "login.png"), full_page=True)
            # a throttled sign-in shows a friendly wait message and disables the button
            page.route("**/api/auth/login", lambda route: route.fulfill(
                status=429, headers={"Retry-After": "3", "Content-Type": "application/json"},
                body='{"detail":"Too many sign-in attempts. Please wait 3 seconds and try again."}'))
            page.fill("#login-user", "admin")
            page.fill("#login-pass", "adminpass1")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_function(
                "document.querySelector('#login-error').textContent.includes('Please wait')", timeout=5000)
            assert page.get_by_role("button", name="Sign in").is_disabled()
            page.unroute("**/api/auth/login")
            page.wait_for_function("!document.querySelector('#login-form button[type=submit]').disabled", timeout=8000)
            # successful login should reveal the app
            page.fill("#login-user", "admin")
            page.fill("#login-pass", "adminpass1")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_selector("#view h2, nav.nav, #app-shell", timeout=10000)
            page.wait_for_timeout(400)
            page.locator("#login-gate").wait_for(state="hidden", timeout=10000)
            base = f"http://127.0.0.1:{port}"
            headers = {"Authorization": "Bearer " + page.evaluate("LogbookAPI.getToken()")}
            equipment = page.request.post(base + "/api/equipment", headers=headers, data={
                "id":"eq_login", "values":{"fld_tag":"P-102"},
            })
            assert equipment.ok, equipment.text()
            issued = page.request.post(base + "/api/equipment/qr-codes", headers=headers, data={"ids":["eq_login"]})
            code = issued.json()["codes"]["eq_login"]
            phone = browser.new_page(viewport={"width":390,"height":844},is_mobile=True,has_touch=True)
            phone.goto(base + "/q/" + code)
            phone.get_by_role("heading",name="Sign in to log readings").wait_for()
            (SHOT / "v0.7").mkdir(exist_ok=True)
            phone.screenshot(path=str(SHOT / "v0.7" / "qr-phone-login.png"),full_page=True)
            phone.get_by_label("Username").fill("admin")
            phone.get_by_label("Password").fill("adminpass1")
            phone.get_by_role("button",name="Sign in",exact=True).click()
            phone.get_by_role("form",name="Quick entry").wait_for()
            assert phone.locator("#operator").inner_text() == "admin"
            assert phone.get_by_role("button", name="Sign out").is_visible()
            page.get_by_role("button",name="Profile",exact=True).click()
            page.locator("#qr-own-sessions").get_by_role("button",name="Sign out").click()
            page.get_by_text("No active phone sessions.").wait_for()
            phone.reload()
            phone.get_by_role("heading",name="Sign in to log readings").wait_for()
            browser.close()
    finally:
        server.should_exit = True
    assert (SHOT / "06-login.png").is_file()


def test_browser_retains_catalog_edit_on_conflict(live_url):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True)
        page = browser.new_page()
        seeded = page.request.post(live_url + "/api/records", data={"id": "browser-conflict", "notes": "original"})
        assert seeded.ok
        original = seeded.json()
        page.goto(live_url)
        page.wait_for_function("() => window.Logbook && Logbook.getState().records.some(r => r.id === 'browser-conflict')")
        edit = page.request.post(live_url + "/api/records", data={
            "id": original["id"], "revision": original["revision"], "notes": "committed elsewhere",
        })
        assert edit.ok
        page.evaluate("""() => {
            Logbook.getState().records.find(r => r.id === 'browser-conflict').notes = 'local draft';
            Logbook.persist();
        }""")
        page.get_by_role("status").get_by_text("Save conflict · changes unsaved").wait_for()
        assert page.evaluate("Logbook.getState().records.find(r => r.id === 'browser-conflict').notes") == "local draft"
        rows = page.request.get(live_url + "/api/records").json()
        assert next(record for record in rows if record["id"] == original["id"])["notes"] == "committed elsewhere"
        browser.close()


def test_scoped_logbook_handover_and_record_approval_in_chromium(tmp_path):
    import socket
    from datetime import datetime, timedelta
    from io import BytesIO
    from zoneinfo import ZoneInfo
    from uuid import uuid4
    from PIL import Image

    from fastapi.testclient import TestClient
    from playwright.sync_api import expect, sync_playwright
    from logentra_server.app import create_app
    from logentra_server.config import Settings
    from logentra_server.models import Record, Signoff

    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")
    app = create_app(Settings(database_url=f"sqlite:///{tmp_path}/scoped-browser.db", profile="production",
                              attachments_dir=tmp_path / "attachments", bootstrap_admin_username="admin",
                              bootstrap_admin_password="synthetic-scoped-browser"))
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        token = client.post("/api/auth/login", json={
            "username": "admin", "password": "synthetic-scoped-browser",
        }).json()["token"]
        admin = {"Authorization": "Bearer " + token}
        assert client.post("/api/sites", headers=admin, json={
            "id": "browser-site", "name": "Northbrook Works", "areas": [{"id": "browser-zone", "name": "Zone"}],
        }).status_code == 201
        assert client.post("/api/users", headers=admin, json={
            "username": "scoped-browser", "display_name": "Lena Tan", "password": "synthetic-scoped-browser",
            "role": "technician",
            "site_id": "browser-site", "area_id": "browser-zone",
        }).status_code == 201
        assert client.post("/api/users", headers=admin, json={
            "username": "review-browser", "display_name": "Amir Rahman", "password": "synthetic-scoped-browser",
            "role": "supervisor", "site_id": "browser-site", "area_id": "browser-zone",
        }).status_code == 201

        def create(path, data):
            response = client.post("/api/" + path, headers=admin, json=data)
            assert response.status_code == 201, response.text
            return response.json()

        singapore = ZoneInfo("Asia/Singapore")
        start = datetime.now(singapore) - timedelta(minutes=35)
        pattern = create("shift-patterns", {"site_id": "browser-site", "name": "Utilities", "timezone": singapore.key})
        definition = create(f"shift-patterns/{pattern['id']}/definitions", {
            "code": "A", "name": "Utilities shift", "start_time": start.strftime("%H:%M"), "duration_minutes": 180,
        })
        crew = create("crews", {"site_id": "browser-site", "name": "Crew A"})
        roster = client.put("/api/roster", headers=admin, json=[{
            "shift_definition_id": definition["id"], "date": start.date().isoformat(),
            "area_id": "browser-zone", "crew_id": crew["id"],
        }])
        assert roster.status_code == 200, roster.text
        for item in (
            {"id": "browser-allowed", "values": {"fld_tag": "P-101"}, "site_id": "browser-site", "area_id": "browser-zone"},
            {"id": "browser-denied", "values": {"fld_tag": "P-102"}},
        ):
            assert client.post("/api/equipment", headers=admin, json=item).status_code == 201
        assert client.patch("/api/equipment/browser-allowed", headers=admin, json={
            "params": [{"key": "vibration", "label": "Vibration", "max": 5, "unit": "mm/s"}],
        }).status_code == 200
        issued = client.post("/api/equipment/qr-codes", headers=admin, json={"ids": ["browser-allowed"]}).json()
        code = issued["codes"]["browser-allowed"]
        image = BytesIO()
        Image.new("RGB", (8, 8)).save(image, "PNG")
        saved_photo = client.post(f"/api/qr/{code}/entry", headers=admin,
                                  data={"entry_id": str(uuid4()), "values": '{"vibration":2.0}'},
                                  files={"photos": ("scoped.png", image.getvalue(), "image/png")})
        assert saved_photo.status_code == 200, saved_photo.text
        assert client.post("/api/templates", headers=admin, json={
            "id": "browser-template", "name": "Pump commissioning", "kind": "commissioning",
            "columns": [
                {"id": "browser-result", "key": "result", "label": "Result", "type": "passfail"},
                {"id": "browser-reading", "key": "reading", "label": "Reading", "type": "number"},
            ],
            "rows": [{"id": "browser-item", "label": "Inspect coupling guard"}],
        }).status_code == 201

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    app = create_app(app.state.settings)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(.05)
        assert server.started
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"))
            def login(username):
                page = browser.new_page(timezone_id="Europe/London")
                page.goto(url)
                page.fill("#login-user", username)
                page.fill("#login-pass", "synthetic-scoped-browser")
                page.get_by_role("button", name="Sign in").click()
                page.locator("#login-gate").wait_for(state="hidden")
                return page

            settings_page = login("admin")
            notice = settings_page.get_by_role("status").filter(
                has_text="Set your site timezone so log times are shown correctly")
            expect(notice).to_be_visible()
            notice.get_by_role("button", name="Settings").click()
            timezone_input = settings_page.get_by_label("IANA timezone")
            expect(timezone_input).to_have_value("")
            timezone_input.fill("Asia/Singapore")
            settings_page.get_by_role("button", name="Save site").click()
            expect(notice).to_have_count(0)
            assert settings_page.request.get(url + "/api/bootstrap", headers=admin).json()["meta"][
                "sitesMissingTimezone"] == []
            settings_page.close()

            page = login("scoped-browser")
            page.evaluate("Logbook.goto('records')")
            page.get_by_role("button", name="New record").click()
            assert page.locator("#m-eq option").all_text_contents() == ["P-101"]
            with page.expect_response(lambda response: response.url.endswith("/api/sync")) as created:
                page.locator("#m-go").click()
            assert created.value.ok
            page.locator("#rec-notes").fill("Scoped browser update")
            with page.expect_response(lambda response: response.url.endswith("/api/sync")) as saved:
                page.get_by_role("button", name="Save").click()
            assert saved.value.ok
            page.wait_for_function("Logbook.getState().records.some(record => record.revision === 2)")
            recovered = page.request.get(url + "/api/records", headers=admin).json()[0]
            assert recovered["notes"] == "Scoped browser update"
            assert recovered["equipmentId"] == "browser-allowed"
            page.evaluate("Logbook.goto('logbook')")
            assert page.locator("#history-equipment option").all_text_contents() == ["P-101"]
            photo = page.get_by_role("button", name="Open photo scoped.png").locator("img")
            photo.wait_for()
            photo.evaluate("(image) => image.decode()")
            now = datetime.now(singapore)
            expect(page.locator("#log-date")).to_have_value(now.date().isoformat())
            assert page.locator("#log-time").input_value() in {
                (now + timedelta(minutes=delta)).strftime("%H:%M") for delta in (-1, 0, 1)
            }
            local = now - timedelta(minutes=30)
            page.locator("#log-date").fill(local.date().isoformat())
            page.locator("#log-time").fill(local.strftime("%H:%M"))
            page.locator('input[data-param="vibration"]').fill("8.2")
            with page.expect_response(lambda response: response.url.endswith("/api/readings/bulk")) as saved:
                page.get_by_role("button", name="Save entry").click()
            assert saved.value.ok
            page.get_by_role("button", name="Shift log", exact=True).click()
            expect(page.locator(".shift-item").get_by_text(f"8.2 mm/s at {local.strftime('%H:%M')}", exact=False)).to_be_visible()

            page.evaluate("Logbook.goto('records')")
            page.get_by_role("button", name="Open", exact=True).click()
            page.get_by_role("radio", name="Fail").check()
            page.locator(".check-item input[type=number]").fill("8.2")
            page.get_by_role("button", name="Add punch").click()
            page.locator("#m-desc").fill("Replace coupling guard")
            with page.expect_response(lambda response: response.url.endswith("/api/sync")) as saved:
                page.locator("#m-save").click()
            assert saved.value.ok
            page.get_by_role("button", name="Submit for approval").click()
            expect(page.get_by_text("Waiting for approval", exact=True)).to_be_visible()
            expect(page.locator("#rec-notes")).to_be_disabled()
            expect(page.get_by_role("button", name="Add punch")).to_have_count(0)

            reviewer = login("review-browser")
            reviewer.evaluate("Logbook.goto('records')")
            reviewer.get_by_role("button", name="Open", exact=True).click()
            reviewer.get_by_role("button", name="Approve", exact=True).click()
            dialog = reviewer.get_by_role("dialog")
            expect(dialog.get_by_text("Replace coupling guard")).to_be_visible()
            dialog.get_by_label("Comment (optional)").fill("Checked on rounds")
            dialog.get_by_role("button", name="Approve", exact=True).click()
            expect(reviewer.locator(".pill.ok").get_by_text("Approved", exact=True)).to_be_visible()
            expect(reviewer.locator("#rec-notes")).to_be_disabled()
            expect(reviewer.get_by_role("radio", name="Fail")).to_be_disabled()
            trail = reviewer.locator("#record-audit")
            expect(trail.get_by_text("Amir Rahman", exact=False).first).to_be_visible()
            expect(trail.get_by_text("Lena Tan", exact=False).first).to_be_visible()
            expect(trail).not_to_contain_text("review-browser")
            expect(trail).not_to_contain_text("scoped-browser")
            expect(trail.get_by_text("Raised punch: Replace coupling guard")).to_be_visible()
            punch = reviewer.get_by_role("row").filter(has_text="Replace coupling guard")
            expect(punch.get_by_text("Open", exact=True)).to_be_visible()
            expect(punch.get_by_role("button", name="Edit")).to_have_count(0)
            expect(punch.get_by_role("button", name="Delete")).to_have_count(0)
            punch.get_by_role("button", name="Close", exact=True).click()
            expect(punch.get_by_text("Closed", exact=True)).to_be_visible()
            expect(punch.get_by_role("button", name="Close", exact=True)).to_have_count(0)
            closed_event = trail.locator(".timeline-row").filter(has_text="Closed punch: Replace coupling guard")
            expect(closed_event).to_contain_text("Amir Rahman")
            expect(reviewer.locator(".pill.ok").get_by_text("Approved", exact=True)).to_be_visible()
            expect(reviewer.locator("#rec-notes")).to_be_disabled()
            expect(reviewer.get_by_role("radio", name="Fail")).to_be_disabled()
            expect(reviewer.get_by_role("button", name="Add punch")).to_have_count(0)

            with app.state.SessionLocal.begin() as db:
                db.add(Record(id="legacy_inspection", equipment_id="browser-allowed", template_name="Legacy inspection",
                              created_at="2026-10-02", updated_at="2026-10-02", status="approved",
                              approved_by="Amir Rahman", approved_at="2026-10-02",
                              signoff=Signoff(id="legacy_signoff", name="Amir Rahman", signed_at="2026-10-02")))
            reviewer.reload()
            reviewer.evaluate("Logbook.goto('records')")
            reviewer.get_by_role("row").filter(has_text="Legacy inspection").get_by_role("button", name="Open").click()
            legacy_event = reviewer.locator("#record-audit .timeline-row").filter(has_text="Signed (before 0.7.1)")
            expect(legacy_event).to_contain_text("2026-10-02")
            expect(legacy_event.locator("time")).to_have_attribute("datetime", "2026-10-02")
            expect(legacy_event.locator("time")).to_have_text("")
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_qr_print_and_phone_quick_entry(live_url):
    from io import BytesIO
    from openpyxl import load_workbook
    from PIL import Image

    from playwright.sync_api import expect, sync_playwright

    shots = SHOT / "v0.7"
    shots.mkdir(exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        desktop = browser.new_page(viewport={"width": 1440, "height": 1000})
        bootstrap = desktop.request.get(live_url + "/api/bootstrap")
        if not bootstrap.json()["equipment"]:
            assert desktop.request.post(live_url + "/api/demo").ok
        desktop.goto(live_url)
        desktop.wait_for_function("window.Logbook?.getState().equipment.length > 0")
        desktop.evaluate("Logbook.goto('equipment')")
        desktop.get_by_role("button", name="QR tags", exact=True).click()
        expect(desktop.get_by_role("heading", name="Print QR tags")).to_be_visible()
        desktop.get_by_role("checkbox", name="Select P-101", exact=True).check()
        desktop.get_by_role("button", name="Select visible", exact=True).click()
        desktop.get_by_label("Start at position").fill("3")
        sheet = desktop.frame_locator('iframe[title="Label sheet preview"]')
        expect(sheet.locator(".label")).to_have_count(21)
        expect(sheet.locator(".label").nth(2)).to_contain_text("P-101")
        expect(sheet.locator(".label").nth(2)).to_contain_text("Pump")
        preview = desktop.locator(".qr-preview-stage").bounding_box()
        iframe = desktop.locator(".qr-preview-stage iframe").bounding_box()
        assert preview and iframe
        native_width = sheet.locator(".sheet").evaluate("(sheet) => sheet.getBoundingClientRect().width")
        scale = iframe["width"] / native_width
        for cell in (sheet.locator(".label").first, sheet.locator(".label").last):
            rect = cell.evaluate("(cell) => cell.getBoundingClientRect().toJSON()")
            assert iframe["x"] + rect["left"] * scale >= preview["x"] - 1
            assert iframe["y"] + rect["top"] * scale >= preview["y"] - 1
            assert iframe["x"] + rect["right"] * scale <= preview["x"] + preview["width"] + 1
            assert iframe["y"] + rect["bottom"] * scale <= preview["y"] + preview["height"] + 1
        desktop.screenshot(path=str(shots / "qr-print-tags.png"), full_page=True)
        issued = desktop.request.post(live_url + "/api/equipment/qr-codes", data={"ids": ["eq_p101", "eq_ahu12", "eq_m204", "eq_tk03"]})
        assert issued.ok, issued.text()
        code = issued.json()["codes"]["eq_p101"]

        phone = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        phone.goto(f"{live_url}/q/{code}")
        expect(phone.get_by_role("heading", name="P-101")).to_be_visible()
        phone.get_by_label("Your name").fill("Plant operator")
        for label, value in (("Flow", "51"), ("Discharge pressure", "3.3"), ("Vibration", "6.2"),
                             ("Bearing temperature", "61")):
            phone.get_by_label(label, exact=True).fill(value)
        phone.get_by_label("Note", exact=False).fill("Bearing vibration above the configured limit.")
        expect(phone.get_by_text("Out of range", exact=True).first).to_be_visible()
        expect(phone.get_by_text("OK", exact=True)).to_have_count(3)
        expect(phone.locator("#reading-warning")).to_contain_text("1 out of range")
        expect(phone.get_by_text("Last logged", exact=False)).to_be_visible()
        expect(phone.locator(".equipment-card")).to_contain_text("Pump")
        photo = BytesIO()
        Image.new("RGB", (32, 24), "#658399").save(photo, "PNG")
        for name in ("pump.png", "inspection.png"):
            with phone.expect_file_chooser() as picker:
                phone.get_by_role("button", name="Add photo (0 of 3)" if name == "pump.png"
                                  else "Replace photo 1", exact=True).click()
            picker.value.set_files({"name": name, "mimeType": "image/png", "buffer": photo.getvalue()})
            expect(phone.locator(".photo-list img")).to_have_attribute("alt", name.replace(".png", ".jpg"))
        expect(phone.get_by_role("button", name="Add photo (1 of 3)")).to_be_visible()
        expect(phone.locator(".photo-list figcaption")).to_contain_text("KB")
        phone.screenshot(path=str(shots / "qr-phone-entry.png"), full_page=True)
        phone.emulate_media(color_scheme="dark")
        phone.screenshot(path=str(shots / "qr-phone-entry-dark.png"), full_page=True)
        phone.emulate_media(color_scheme="light")
        phone.get_by_role("button", name="Save 4 readings").click()
        expect(phone.get_by_role("heading", name="Readings saved")).to_be_visible()
        desktop.reload()
        desktop.wait_for_function("Logbook.getState().logs.some(entry => entry.photos?.length)")
        desktop.evaluate("Logbook.goto('logbook', {logEq:'eq_p101'})")
        thumbnail = desktop.get_by_role("button", name="Open photo inspection.jpg").locator("img")
        expect(thumbnail).to_be_visible()
        expect(thumbnail).to_have_attribute("src", re.compile("^blob:"))
        thumbnail.evaluate("(image) => image.decode()")
        desktop.screenshot(path=str(shots / "desktop-reading-photos.png"), full_page=True)
        phone.screenshot(path=str(shots / "qr-phone-saved.png"), full_page=True)
        phone.get_by_role("button", name="Raise work order").click()
        phone.get_by_role("button", name="Create work order").click()
        expect(phone.get_by_role("status").get_by_text("Work order created · Inspect P-101")).to_be_visible()

        phone.goto(f"{live_url}/q/{code}")
        phone.get_by_label("Your name").fill("Plant operator")
        note = "Guard inspected with pump stopped."
        phone.get_by_label("Note", exact=False).fill(note)
        with phone.expect_file_chooser() as note_picker:
            phone.get_by_role("button", name="Add photo (0 of 3)", exact=True).click()
        note_picker.value.set_files({"name": "guard.png", "mimeType": "image/png", "buffer": photo.getvalue()})
        expect(phone.locator(".photo-list img")).to_have_attribute("alt", "guard.jpg")
        phone.get_by_role("button", name="Save entry", exact=True).click()
        expect(phone.locator("#saved-summary")).to_contain_text("0 readings")
        desktop.reload()
        desktop.wait_for_function("Logbook.getState().logs.some(entry => entry.kind === 'note')")
        desktop.evaluate("Logbook.goto('logbook', {logEq:'eq_p101'})")
        note_row = desktop.get_by_role("row").filter(has_text=note)
        expect(note_row).to_contain_text("Note")
        expect(note_row).to_contain_text("Plant operator")
        expect(note_row).to_contain_text("P-101")
        note_photo = note_row.get_by_role("img", name="guard.jpg")
        expect(note_photo).to_have_attribute("src", re.compile("^blob:"))
        note_photo.evaluate("(image) => image.decode()")
        desktop.emulate_media(media="print")
        expect(note_row).to_be_visible()
        desktop.emulate_media(media="screen")
        desktop.screenshot(path=str(shots / "desktop-reading-photos.png"), full_page=True)
        desktop.evaluate("Logbook.goto('backup')")
        with desktop.expect_download() as downloaded:
            desktop.get_by_role("button", name="Logs CSV", exact=True).click()
        with downloaded.value.path().open(encoding="utf-8-sig", newline="") as exported:
            header, *rows = csv.reader(exported)
        assert header == [
            "tag", "category", "date", "time", "parameter", "label", "value", "unit",
            "remarks", "enteredBy", "annot_cause", "annot_action", "annot_by", "annot_at",
            "quality", "source", "idempotency_key",
        ]
        assert len(header) == len(set(header))
        assert all(len(row) == len(header) for row in rows)
        assert any(row[header.index("remarks")] == note and row[header.index("source")] == "qr" for row in rows)

        server_csv = desktop.request.get(live_url + "/api/export/readings.csv")
        assert server_csv.ok
        server_note = next(
            row for row in csv.DictReader(server_csv.text().removeprefix("\ufeff").splitlines())
            if row["remarks"] == note
        )
        assert server_note["source"] == "qr"
        assert None not in server_note

        desktop.evaluate("Logbook.goto('import')")
        equipment_columns = ["Tag", "Category", "Location", "Status"]
        for name, columns in (
            ("Equipment CSV", equipment_columns),
            ("Template items CSV", ["item_label", "item_hint"]),
            ("Logs CSV", ["tag", "date", "time", "parameter", "value", "remarks", "enteredBy"]),
        ):
            with desktop.expect_download() as downloaded:
                desktop.get_by_role("button", name=name, exact=True).click()
            with downloaded.value.path().open(encoding="utf-8-sig", newline="") as exported:
                header = next(csv.reader(exported))
            assert header == columns
            assert len(header) == len(set(header))

        desktop.evaluate("""() => {
          const equipment = Logbook.eqById('eq_p101');
          const parameter = Logbook.paramsFor(equipment).find(p => p.key === 'vibration');
          parameter.min = '-5';
          // Equipment sheets export catalog fields, so project the limit into a test field.
          Logbook.getState().equipmentFields.push({id: 'fld_test_min', key: 'test_min', label: 'Minimum'});
          equipment.values.fld_test_min = parameter.min;
          Logbook.goto('equipment');
        }""")
        with desktop.expect_download() as downloaded:
            desktop.get_by_role("button", name="Export CSV", exact=True).click()
        with downloaded.value.path().open(encoding="utf-8-sig", newline="") as exported:
            reader = csv.DictReader(exported)
            assert reader.fieldnames == [*equipment_columns, "Minimum"]
            assert len(reader.fieldnames) == len(set(reader.fieldnames))
            pump = next(row for row in reader if row["Tag"] == "P-101")
        assert pump["Minimum"] == "-5"

        with desktop.expect_download() as downloaded:
            desktop.get_by_role("button", name="Export Excel", exact=True).click()
        with downloaded.value.path().open("rb") as exported:
            workbook = load_workbook(exported, read_only=True)
            try:
                headers, *rows = workbook.active.iter_rows()
                columns = {cell.value: index for index, cell in enumerate(headers)}
                pump = next(row for row in rows if row[columns["Tag"]].value == "P-101")
                minimum = pump[columns["Minimum"]]
                assert minimum.value == -5 and minimum.data_type == "n"
            finally:
                workbook.close()

        printed = browser.new_page(viewport={"width":850,"height":1240})
        printed.goto(live_url + "/tags/print?ids=eq_p101,eq_ahu12,eq_m204,eq_tk03&start=3")
        expect(printed.locator(".label")).to_have_count(21)
        printed.screenshot(path=str(shots / "qr-label-sheet.png"),full_page=True)

        spare = desktop.request.post(live_url + "/api/equipment",data={
            "id":"eq_qr_compact", "values":{"fld_tag":"AHU-12-TRAINING"},
            "params":[{"key":f"reading_{index}","label":f"Reading {index + 1}","unit":"Pa","max":20}
                      for index in range(7)],
        })
        assert spare.ok, spare.text()
        issued = desktop.request.post(live_url + "/api/equipment/qr-codes",data={"ids":["eq_qr_compact"]})
        compact = issued.json()["codes"]["eq_qr_compact"]
        phone.goto(f"{live_url}/q/{compact}")
        expect(phone.get_by_role("table")).to_be_visible()
        phone.locator("[data-parameter]").first.fill("12,2")
        phone.screenshot(path=str(shots / "qr-phone-table.png"),full_page=True)
        phone.get_by_role("button", name="Save 1 reading").click()
        expect(phone.get_by_role("heading", name="Readings saved")).to_be_visible()
        assert desktop.request.post(live_url + "/api/equipment/eq_qr_compact/qr-code/rotate").ok
        phone.goto(f"{live_url}/q/{compact}")
        expect(phone.get_by_role("heading",name="This tag was replaced")).to_be_visible()
        phone.screenshot(path=str(shots / "qr-phone-replaced.png"),full_page=True)
        browser.close()


def test_ui_shift_log_sign_off_return_and_acknowledge(live_url):
    from datetime import datetime, timedelta, timezone

    from playwright.sync_api import expect, sync_playwright

    shots = SHOT / "v0.7"
    shots.mkdir(exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, color_scheme="light")

        def rest(method, path, data):
            reply = page.request.fetch(live_url + "/api" + path, method=method, data=data)
            assert reply.ok, reply.text()
            return reply.json()

        site = rest("POST","/sites",{"name":"Northbrook Works Training"})
        area = rest("POST",f"/sites/{site['id']}/areas",{"name":"Utilities Training"})
        pattern = rest("POST","/shift-patterns",{"site_id":site["id"],"name":"Training shifts","timezone":"UTC"})
        day_crew = rest("POST","/crews",{"site_id":site["id"],"name":"Crew A"})
        night_crew = rest("POST","/crews",{"site_id":site["id"],"name":"Crew B"})
        lead = rest("POST","/users",{"username":"night-lead","display_name":"Night lead",
                                    "password":"example-password","role":"technician"})
        equipment = rest("POST","/equipment",{"id":"eq_shift_pump","values":{"fld_tag":"P-102"},
                        "site_id":site["id"],"area_id":area["id"],
                        "params":[{"key":"vibration","label":"Vibration","unit":"mm/s","max":4.5}]})
        rest("POST","/readings",{"equipment_id":equipment["id"],"parameter":"vibration","value":6.2,
                                "ts":datetime.now(timezone.utc).isoformat()})
        rest("POST","/work-orders",{"title":"Inspect P-102 bearings","equipment_id":equipment["id"],"priority":"high"})
        now = datetime.now(timezone.utc)
        start = now - timedelta(minutes=15)
        incoming = start + timedelta(minutes=60)
        roster = []
        for code, name, moment, crew in [("A","Day shift",start,day_crew),("B","Night shift",incoming,night_crew)]:
            definition = rest("POST",f"/shift-patterns/{pattern['id']}/definitions",{
                "code":code,"name":name,"start_time":moment.strftime("%H:%M"),"duration_minutes":60,
            })
            roster.append({"shift_definition_id":definition["id"],"date":moment.date().isoformat(),
                           "area_id":area["id"],"crew_id":crew["id"],"lead_user_id":lead["id"] if code == "B" else None})
        rest("PUT","/roster",roster)
        page.goto(live_url)
        page.get_by_role("button", name="Shift log", exact=True).click()
        expect(page.get_by_role("heading",name="Add log entry")).to_be_visible()
        composer = page.locator("#shift-entry-form")
        composer.get_by_label("Your name").fill("Plant operator")
        composer.get_by_label("Title").fill("Cooling pump inspection")
        composer.locator("select[name=category_id]").select_option(label="Safety")
        composer.locator("select[name=severity]").select_option("high")
        composer.get_by_label("Shift entry").fill("Inspect the bearings on the next round.")
        composer.get_by_label("Add to handover").check()
        composer.get_by_role("button",name="Add entry").click()
        expect(page.locator(".shift-item").get_by_text("Cooling pump inspection")).to_be_visible()
        expect(page.get_by_role("button",name="Sign off and hand over")).to_be_enabled()
        page.get_by_label("Outgoing summary").fill("Watch the cooling loop under load.")
        expect(page.get_by_role("button", name="All 3", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="In handover 3", exact=True)).to_be_visible()
        expect(page.locator(".timeline-dot")).to_have_count(3)
        page.get_by_role("button", name="Readings 1", exact=True).click()
        expect(page.locator(".timeline-dot")).to_have_count(1)
        page.get_by_role("button", name="All 3", exact=True).click()
        expect(page.locator(".timeline-dot")).to_have_count(3)
        expect(page.locator(".shift-stepper [aria-current=step]")).to_contain_text("Draft")
        expect(page.locator(".shift-context")).to_contain_text("Handover due")
        expect(page.get_by_label("Outgoing summary")).to_have_value("Watch the cooling loop under load.")
        page.screenshot(path=str(shots / "handover-outgoing.png"), full_page=True)
        page.evaluate("LogbookTheme.apply('dark')")
        page.screenshot(path=str(shots / "handover-outgoing-dark.png"), full_page=True)
        page.evaluate("LogbookTheme.apply('light')")
        page.get_by_role("button",name="Sign off and hand over").click()
        expect(page.get_by_role("heading",name="Acknowledge handover")).to_be_visible()
        expect(page.get_by_text("Watch the cooling loop under load.", exact=True)).to_be_visible()
        page.screenshot(path=str(shots / "handover-incoming.png"), full_page=True)
        expect(page.locator(".shift-waiting")).to_contain_text("Acknowledge by")
        expect(page.get_by_role("heading", name="Audit trail")).to_be_visible()
        page.locator("#shift-return-form").get_by_role("textbox").fill("Include the bearing inspection.")
        page.get_by_role("button",name="Return handover",exact=True).click()
        expect(page.get_by_text("Version 2 · draft",exact=True)).to_be_visible()
        page.get_by_role("button",name="Open shift log").click()
        expect(page.get_by_role("button",name="Sign off and hand over")).to_be_enabled()
        page.get_by_role("button",name="Sign off and hand over").click()
        expect(page.get_by_role("button",name="Acknowledge",exact=True)).to_be_enabled()
        page.get_by_role("button",name="Acknowledge",exact=True).click()
        expect(page.get_by_text("Unseen at acknowledgement · 3",exact=True)).to_be_visible()
        page.get_by_role("button",name="Shifts & rosters",exact=True).click()
        page.locator("#shift-view select[name=site]").select_option(site["id"])
        page.get_by_role("button",name="Handover & escalation",exact=True).click()
        expect(page.get_by_label("Acknowledge within (minutes)")).to_have_value("30")
        page.screenshot(path=str(shots / "handover-escalation.png"), full_page=True)
        browser.close()


def test_admin_screens(tmp_path, unused_tcp_port):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")

    import httpx
    from playwright.sync_api import expect, sync_playwright

    from sqlalchemy import create_engine

    from logentra_server.models import AuditLog

    db_path = tmp_path / "admin.db"
    server = _start_server(
        db_path, unused_tcp_port, auth_mode="users",
        bootstrap_admin_username="admin", bootstrap_admin_password="adminpass1",
    )
    url = f"http://127.0.0.1:{unused_tcp_port}"
    try:
        with httpx.Client(base_url=url) as api:
            token = api.post("/api/auth/login", json={"username": "admin", "password": "adminpass1"}).json()["token"]
            api.headers["Authorization"] = f"Bearer {token}"
            site = api.post("/api/sites", json={
                "name": "Northbrook Works", "areas": [{"name": "Pump House"}, {"name": "Utilities"}],
            }).json()
            assert api.post("/api/users", json={
                "username": "supervisor", "role": "supervisor", "password": "supervisorpass1",
            }).status_code == 201

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("dialog", lambda popup: popup.accept())
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))

            def sign_in(username, password, *, temporary=False):
                page.locator("#login-user").fill(username)
                page.locator("#login-pass").fill(password)
                page.get_by_role("button", name="Sign in", exact=True).click()
                if temporary:
                    expect(page.locator("#required-password")).to_be_visible()
                else:
                    expect(page.locator("#login-gate")).to_be_hidden()

            def change_password(old, new, *, temporary=False):
                panel = page.locator("#required-password" if temporary else "#admin-profile")
                panel.get_by_label("Temporary password" if temporary else "Current password").fill(old)
                panel.get_by_label("New password", exact=True).fill(new)
                panel.get_by_label("Confirm new password").fill(new)
                panel.get_by_role("button", name="Change password").click()
                expect(page.get_by_text("Password changed. Sign in again.")).to_be_visible()

            page.goto(url)
            sign_in("admin", "adminpass1")
            page.get_by_role("button", name="Users & roles").click()
            users = page.locator("#admin-users")
            users.get_by_role("button", name="Add user").click()
            editor = page.get_by_role("dialog", name="Add user")
            editor.get_by_label("Username").fill("pump-tech")
            editor.get_by_label("Display name").fill("Pump Technician")
            editor.get_by_label("Password", exact=True).fill("original-pass1")
            editor.get_by_label("Role", exact=True).select_option(label="viewer")
            editor.get_by_label("Site", exact=True).select_option(site["id"])
            editor.get_by_label("Area", exact=True).select_option(label="Pump House")
            editor.get_by_role("button", name="Create user").click()

            row = users.get_by_role("row").filter(has_text="pump-tech")
            expect(row).to_contain_text("Northbrook Works")
            expect(row).to_contain_text("Pump House")
            expect(row.get_by_role("button", name="Delete", exact=True)).to_have_count(0)
            row.get_by_role("button", name="Edit user").click()
            editor = page.get_by_role("dialog", name="Edit user")
            editor.get_by_label("Role", exact=True).select_option(label="technician")
            editor.get_by_label("Area", exact=True).select_option(label="Utilities")
            editor.get_by_label("Email").fill("pump-tech@example.test")
            editor.get_by_label("Active", exact=True).uncheck()
            editor.get_by_role("button", name="Save user").click()
            expect(row).to_contain_text("technician")
            expect(row).to_contain_text("Utilities")
            expect(row).to_contain_text("Inactive")
            row.get_by_role("button", name="Edit user").click()
            editor.get_by_label("Active", exact=True).check()
            editor.get_by_role("button", name="Save user").click()
            expect(row.get_by_text("Active", exact=True)).to_be_visible()

            users.get_by_role("button", name="Add role").click()
            role_editor = page.get_by_role("dialog", name="Add role")
            role_editor.get_by_label("Role name").fill("Rounds reader")
            role_editor.get_by_label("readings.read", exact=True).check()
            role_editor.get_by_role("button", name="Save role").click()
            role_row = users.get_by_role("row").filter(has_text="Rounds reader")
            role_row.get_by_role("button", name="Edit role").click()
            role_editor = page.get_by_role("dialog", name="Edit role")
            role_editor.get_by_label("Description").fill("Reviews pump readings")
            role_editor.get_by_role("button", name="Save role").click()
            expect(role_row).to_contain_text("Reviews pump readings")
            role_row.get_by_role("button", name="Edit role").click()
            role_editor.get_by_role("button", name="Delete role").click()
            expect(role_row).to_have_count(0)

            row.get_by_role("button", name="API keys").click()
            keys = page.get_by_role("dialog", name="API keys for pump-tech")
            keys.get_by_label("Key name").fill("Pump connector")
            keys.get_by_role("button", name="Create key").click()
            secret = page.get_by_role("dialog", name="New API key")
            expect(secret.get_by_label("Secret")).not_to_have_value("")
            secret.get_by_role("button", name="Close").click()
            key_row = keys.get_by_role("row").filter(has_text="Pump connector")
            key_row.get_by_role("button", name="Revoke key").click()
            expect(key_row).to_contain_text("Revoked")
            keys.get_by_label("Key name").fill("Personal key")
            keys.get_by_role("button", name="Create key").click()
            secret.get_by_role("button", name="Close").click()
            expect(keys.get_by_text("Personal key")).to_be_visible()
            keys.get_by_role("button", name="Close").click()

            row.get_by_role("button", name="Reset password").click()
            page.get_by_role("dialog", name="Reset password for pump-tech").get_by_role("button", name="Reset password").click()
            secret = page.get_by_role("dialog", name="Temporary password")
            expect(secret.get_by_label("Secret")).not_to_have_value("")
            temporary_password = secret.get_by_label("Secret").input_value()
            assert len(temporary_password) >= 8
            secret.get_by_role("button", name="Close").click()
            expect(secret).to_have_count(0)

            page.locator("#logout-btn").click()
            sign_in("pump-tech", temporary_password, temporary=True)
            page.reload()
            expect(page.locator("#required-password")).to_be_visible()
            change_password(temporary_password, "changed-pass1", temporary=True)
            sign_in("pump-tech", "changed-pass1")
            expect(page.get_by_role("button", name="Users & roles")).to_have_count(0)
            expect(page.get_by_role("button", name="Audit log")).to_have_count(0)
            page.get_by_role("button", name="Profile", exact=True).click()
            profile = page.locator("#admin-profile")
            expect(profile.get_by_role("button", name="Create key")).to_have_count(0)
            personal = profile.get_by_role("row").filter(has_text="Personal key")
            personal.get_by_role("button", name="Revoke key").click()
            expect(personal).to_contain_text("Revoked")
            change_password("changed-pass1", "profile-pass1")

            engine = create_engine(f"sqlite:///{db_path}")
            with engine.begin() as connection:
                connection.execute(AuditLog.__table__.insert(), [
                    {"id": f"test-audit-{index}", "ts": "2025-03-01T09:00:00Z", "actor": "admin",
                     "action": "update", "entity_type": "user", "entity_id": "test-audit-user"}
                    for index in range(21)
                ])
            engine.dispose()
            sign_in("supervisor", "supervisorpass1")
            expect(page.get_by_role("button", name="Users & roles")).to_have_count(0)
            page.get_by_role("button", name="Audit log").click()
            audit = page.locator("#admin-audit")
            audit.get_by_label("Actor", exact=True).fill("admin")
            audit.get_by_label("Action", exact=True).fill("update")
            audit.get_by_label("Entity type").fill("user")
            audit.get_by_label("Entity ID").fill("test-audit-user")
            audit.get_by_label("From date (UTC)").fill("2025-03-01")
            audit.get_by_label("To date (UTC)").fill("2025-03-01")
            audit.get_by_role("button", name="Apply filters").click()
            expect(audit.get_by_text("Page 1 of 2")).to_be_visible()
            audit.get_by_role("button", name="Next").click()
            expect(audit.get_by_text("Page 2 of 2")).to_be_visible()
            expect(audit.get_by_role("cell", name="test-audit-user", exact=True)).to_have_count(1)
            assert not errors
    finally:
        server.should_exit = True


def test_integrations_areas_and_equipment_location(tmp_path, unused_tcp_port):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")

    import httpx
    from playwright.sync_api import expect, sync_playwright

    server = _start_server(
        tmp_path / "admin-integrations.db", unused_tcp_port, auth_mode="users",
        bootstrap_admin_username="admin", bootstrap_admin_password="adminpass1",
        webhook_private_destinations=True,
    )
    url = f"http://127.0.0.1:{unused_tcp_port}"
    try:
        with httpx.Client(base_url=url) as api:
            token = api.post("/api/auth/login", json={"username": "admin", "password": "adminpass1"}).json()["token"]
            api.headers["Authorization"] = f"Bearer {token}"
            assert api.post("/api/sites", json={"name": "Northbrook Works", "timezone": "UTC"}).status_code == 201
            assert api.post("/api/equipment", json={"tag": "P-101", "values": {"fld_tag": "P-101"}}).status_code == 201
            for role in ("technician", "supervisor"):
                assert api.post("/api/users", json={"username": role, "role": role, "password": "northbrook-pass"}).status_code == 201

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("dialog", lambda popup: popup.accept())
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))

            def sign_in(username, password="northbrook-pass"):
                page.locator("#login-user").fill(username)
                page.locator("#login-pass").fill(password)
                page.get_by_role("button", name="Sign in", exact=True).click()
                expect(page.locator("#login-gate")).to_be_hidden()

            page.goto(url)
            sign_in("supervisor")
            page.get_by_role("button", name="Integrations").click()
            integrations = page.locator("#admin-integrations")
            expect(integrations.get_by_text("Delivery worker:", exact=False)).to_be_visible()
            integrations.get_by_role("button", name="Add webhook").click()
            editor = page.get_by_role("dialog", name="Add webhook")
            webhook_url = "http://127.0.0.1:9/northbrook-events"
            editor.get_by_label("Destination URL").fill(webhook_url)
            editor.get_by_label("record.approved", exact=True).check()
            editor.get_by_label("Generate a signing secret").check()
            editor.get_by_role("button", name="Create webhook").click()
            secret = page.get_by_role("dialog", name="Webhook signing secret")
            expect(secret.get_by_label("Secret")).not_to_have_value("")
            secret.get_by_role("button", name="Close").click()
            expect(secret).to_have_count(0)
            row = integrations.get_by_role("row").filter(has_text=webhook_url)
            expect(row).to_contain_text("record.approved")
            row.get_by_role("button", name="Edit webhook").click()
            editor = page.get_by_role("dialog", name="Edit webhook")
            expect(editor.get_by_label("New signing secret (optional)")).to_have_value("")
            editor.get_by_label("Enabled", exact=True).uncheck()
            editor.get_by_role("button", name="Save webhook").click()
            expect(row).to_contain_text("Disabled")

            page.locator("#logout-btn").click()
            sign_in("admin", "adminpass1")
            page.get_by_role("button", name="Settings", exact=True).first.click()
            areas = page.locator("[data-area-editor]")
            areas.get_by_role("button", name="Add area").click()
            editor = page.get_by_role("dialog", name="Add area")
            editor.get_by_label("Area name").fill("Pump Bay")
            editor.get_by_role("button", name="Create area").click()
            areas.get_by_role("row").filter(has_text="Pump Bay").get_by_role("button", name="Edit area").click()
            editor = page.get_by_role("dialog", name="Edit area")
            editor.get_by_label("Area name").fill("Pump House")
            editor.get_by_role("button", name="Save area").click()
            expect(areas.get_by_text("Pump House", exact=True)).to_be_visible()
            areas.get_by_role("button", name="Add area").click()
            editor = page.get_by_role("dialog", name="Add area")
            editor.get_by_label("Area name").fill("Temporary Bay")
            editor.get_by_role("button", name="Create area").click()
            unused = areas.get_by_role("row").filter(has_text="Temporary Bay")
            unused.get_by_role("button", name="Delete area").click()
            expect(unused).to_have_count(0)

            page.get_by_role("button", name="Equipment", exact=True).click()
            row = page.locator("#eq-grid tbody tr").first
            row.get_by_role("button", name="Edit location").click()
            editor = page.get_by_role("dialog", name="Edit equipment location")
            editor.get_by_label("Site", exact=True).select_option(label="Northbrook Works")
            editor.get_by_label("Area", exact=True).select_option(label="Pump House")
            editor.get_by_role("button", name="Save location").click()
            expect(editor).to_have_count(0)
            expect(row).to_contain_text("Northbrook Works")
            expect(row).to_contain_text("Pump House")
            page.reload()
            page.get_by_role("button", name="Equipment", exact=True).click()
            expect(row).to_contain_text("Pump House")
            row.get_by_role("button", name="Edit location").click()
            editor.get_by_label("Site", exact=True).select_option(label="All sites")
            expect(editor.get_by_label("Area", exact=True)).to_be_disabled()
            editor.get_by_role("button", name="Save location").click()
            expect(editor).to_have_count(0)
            expect(row).not_to_contain_text("Pump House")

            page.locator("#logout-btn").click()
            sign_in("technician")
            expect(page.get_by_role("button", name="Integrations")).to_have_count(0)
            expect(page.get_by_role("button", name="Settings", exact=True)).to_have_count(0)
            page.get_by_role("button", name="Equipment", exact=True).click()
            expect(page.get_by_role("button", name="Edit location")).to_have_count(0)
            assert not errors
    finally:
        server.should_exit = True


def test_notification_admin_and_preferences(tmp_path, unused_tcp_port, monkeypatch):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")

    import httpx
    from playwright.sync_api import expect, sync_playwright

    sent = []

    class StubSMTP:
        def __init__(self, *_args, **_kwargs):
            pass

        def starttls(self, **_kwargs):
            pass

        def send_message(self, message):
            sent.append(message)

        def close(self):
            pass

    monkeypatch.setattr("logentra_server.notifications.email.smtplib.SMTP", StubSMTP)
    server = _start_server(
        tmp_path / "notifications.db", unused_tcp_port, auth_mode="users",
        bootstrap_admin_username="admin", bootstrap_admin_password="adminpass1", role="web",
    )
    url = f"http://127.0.0.1:{unused_tcp_port}"
    try:
        with httpx.Client(base_url=url) as api:
            token = api.post("/api/auth/login", json={"username": "admin", "password": "adminpass1"}).json()["token"]
            api.headers["Authorization"] = f"Bearer {token}"
            for role in ("technician", "supervisor"):
                response = api.post("/api/users", json={
                    "username": role, "role": role, "password": "northbrook-pass",
                })
                assert response.status_code == 201, response.text

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 900})

                def sign_in(username, password="northbrook-pass"):
                    page.locator("#login-user").fill(username)
                    page.locator("#login-pass").fill(password)
                    page.get_by_role("button", name="Sign in", exact=True).click()
                    expect(page.locator("#login-gate")).to_be_hidden()

                page.goto(url)
                sign_in("admin", "adminpass1")
                page.get_by_role("button", name="Notifications", exact=True).click()
                admin = page.locator("#admin-notifications")
                digest = admin.locator("[data-digest-settings]")
                expect(digest.get_by_label("Digest time")).to_have_value("07:00")
                expect(digest.locator("[data-digest-last-run]")).to_have_text("Never")
                digest.get_by_label("Digest time").fill("08:30")
                digest.get_by_role("button", name="Save digest time").click()
                expect(page.get_by_text("Digest time saved.")).to_be_visible()
                expect(digest.get_by_label("Digest time")).to_have_value("08:30")
                builtin = admin.get_by_role("row").filter(has_text="In-app inbox")
                expect(builtin).to_be_visible()
                expect(builtin.get_by_role("button")).to_have_count(0)
                admin.get_by_role("button", name="Add channel").click()
                editor = page.get_by_role("dialog", name="Add channel")
                editor.get_by_label("Channel name").fill("Northbrook email")
                editor.get_by_label("SMTP host").fill("relay.northbrook.example")
                editor.get_by_label("From address").fill("logbook@northbrook.example")
                editor.get_by_label("Password (optional)").fill("fictional-example")
                editor.get_by_role("button", name="Create channel").click()
                row = admin.get_by_role("row").filter(has_text="Northbrook email")
                expect(row).to_contain_text("Set")
                row.get_by_role("button", name="Send test").click()
                sender = page.get_by_role("dialog", name="Send test notification")
                sender.get_by_label("Test recipient (optional)").fill("operator@northbrook.example")
                sender.get_by_role("button", name="Send test").click()
                expect(sender).to_have_count(0)
                assert len(sent) == 1

                row.get_by_role("button", name="Edit channel").click()
                editor = page.get_by_role("dialog", name="Edit channel")
                expect(editor.get_by_label("New password (optional)")).to_have_value("")
                editor.get_by_role("button", name="Close").click()

                admin.get_by_role("button", name="Add channel").click()
                editor = page.get_by_role("dialog", name="Add channel")
                expect(editor.get_by_label("Channel kind").locator('option[value="inbox"]')).to_have_count(0)
                editor.get_by_label("Channel kind").select_option(label="Slack")
                editor.get_by_label("Channel name").fill("Northbrook Slack")
                secret = editor.get_by_label("Webhook URL")
                expect(secret).to_have_attribute("type", "password")
                secret.fill("https://hooks.slack.com/<your-webhook-path>")
                editor.get_by_role("button", name="Create channel").click()
                slack = admin.get_by_role("row").filter(has_text="Northbrook Slack")
                expect(slack).to_contain_text("hooks.slack.com")
                expect(slack).not_to_contain_text("<your-webhook-path>")
                slack.get_by_role("button", name="Send test").click()
                sender = page.get_by_role("dialog", name="Send test notification")
                expect(sender.get_by_text("Posts a sample message to the chat room.")).to_be_visible()
                expect(sender.locator('input[type="email"]')).to_have_count(0)
                sender.get_by_role("button", name="Close").click()

                admin.get_by_role("button", name="Rules", exact=True).click()
                admin.get_by_role("button", name="Add rule").click()
                editor = page.get_by_role("dialog", name="Add notification rule")
                editor.get_by_label("Notification type").select_option(label="Work order created")
                editor.get_by_label("Channel", exact=True).select_option(label="Northbrook Slack")
                expect(editor.get_by_label("Audience").locator("option")).to_have_text(["Chat room"])
                editor.get_by_label("Notification type").select_option(label="Daily summary")
                expect(editor.get_by_label("Mode")).to_have_count(0)
                editor.get_by_label("Notification type").select_option(label="Work order created")
                expect(editor.get_by_label("Mode").locator("option")).to_have_text(["Immediately", "In the daily digest"])
                expect(editor.locator('input[name="target"]')).to_have_value("-")
                expect(editor.get_by_text("Everyone in the room can read what this rule sends.")).to_be_visible()
                page.set_viewport_size({"width": 390, "height": 844})
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                page.set_viewport_size({"width": 1440, "height": 900})
                editor.get_by_label("Channel", exact=True).select_option(label="Northbrook email")
                editor.get_by_label("Audience").select_option(label="User")
                editor.get_by_label("Target").select_option(label="technician")
                editor.get_by_role("button", name="Create rule").click()
                expect(admin.get_by_role("row").filter(has_text="Work order created")).to_be_visible()

                assert api.post("/api/work-orders", json={"title": "Inspect P-101"}).status_code == 201
                admin.get_by_role("button", name="Delivery log").click()
                expect(admin.get_by_text("Missing or invalid email")).to_be_visible()
                expect(admin.get_by_label("Delivery state").locator("option[value=held]")).to_have_text("held")
                expect(admin.get_by_label("Delivery state").locator("option[value=digested]")).to_have_text("digested")

                admin.get_by_role("button", name="Presets", exact=True).click()
                for title in ("Inbox basics", "Maintenance email", "Daily summary", "Plant chat room"):
                    expect(admin.get_by_role("heading", name=title, exact=True)).to_be_visible()
                preset = admin.get_by_role("region", name="Inbox basics")
                page.set_viewport_size({"width": 390, "height": 844})
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                preset.get_by_role("button", name="Preview").focus()
                page.keyboard.press("Enter")
                expect(preset.get_by_role("status")).to_have_text("Would create 4, skipped 0.")
                expect(preset.get_by_role("cell", name="Work order assigned")).to_be_visible()
                preset.get_by_role("button", name="Apply", exact=True).click()
                expect(preset.get_by_role("status")).to_have_text("Created 4, skipped 0.")
                admin.get_by_role("button", name="Rules", exact=True).click()
                expect(admin.get_by_text("From preset", exact=True)).to_have_count(4)
                admin.get_by_role("button", name="Presets", exact=True).click()
                page.once("dialog", lambda message: message.accept())
                preset.get_by_role("button", name="Remove (4)").click()
                expect(preset.get_by_role("status")).to_have_text("Removed 4.")
                admin.get_by_role("button", name="Rules", exact=True).click()
                expect(admin.get_by_role("row").filter(has_text="Work order created")).to_be_visible()
                expect(admin.get_by_text("From preset", exact=True)).to_have_count(0)
                page.set_viewport_size({"width": 1440, "height": 900})

                page.locator("#logout-btn").click()
                sign_in("supervisor")
                page.get_by_role("button", name="Notifications", exact=True).click()
                expect(admin.get_by_role("button", name="Rules", exact=True)).to_be_visible()
                expect(admin.get_by_role("button", name="Channels", exact=True)).to_have_count(0)
                admin.get_by_role("button", name="Delivery log").click()
                expect(admin.get_by_text("Missing or invalid email")).to_be_visible()

                page.locator("#logout-btn").click()
                sign_in("technician")
                expect(page.get_by_role("button", name="Notifications", exact=True)).to_have_count(0)
                page.get_by_role("button", name="Profile", exact=True).click()
                prefs = page.locator("[data-notification-prefs]")
                order_prefs = prefs.get_by_role("group", name="Work order created")
                order_prefs.get_by_label("Opt out").check()
                order_prefs.get_by_label("Include in my daily digest").check()
                expect(prefs.get_by_text("Always immediate")).to_be_visible()
                prefs.get_by_role("button", name="Save preferences").click()
                expect(page.get_by_text("Notification preferences saved.")).to_be_visible()
                page.reload()
                page.get_by_role("button", name="Profile", exact=True).click()
                expect(order_prefs.get_by_label("Opt out")).to_be_checked()
                expect(order_prefs.get_by_label("Include in my daily digest")).to_be_checked()
    finally:
        server.should_exit = True


def test_notification_links_and_users_only_settings(tmp_path, unused_tcp_port):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")

    import httpx
    from playwright.sync_api import expect, sync_playwright

    server = _start_server(
        tmp_path / "notification-links.db", unused_tcp_port, auth_mode="users",
        bootstrap_admin_username="admin", bootstrap_admin_password="northbrook-admin", role="web",
    )
    url = f"http://127.0.0.1:{unused_tcp_port}"
    try:
        with httpx.Client(base_url=url) as api:
            token = api.post("/api/auth/login", json={"username": "admin", "password": "northbrook-admin"}).json()["token"]
            api.headers["Authorization"] = f"Bearer {token}"
            role = api.post("/api/roles", json={"name": "Site administrator", "permissions": ["users.manage", "equipment.read"]})
            assert role.status_code == 201, role.text
            created = api.post("/api/users", json={"username": "site-admin", "password": "northbrook-sites",
                                                   "role_id": role.json()["id"]})
            assert created.status_code == 201, created.text
            assert api.post("/api/sites", json={"name": "Northbrook Works", "timezone": "UTC"}).status_code == 201

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True)

            def open_after_login(view, username, password):
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page.goto(f"{url}/?view={view}")
                page.locator("#login-user").fill(username)
                page.locator("#login-pass").fill(password)
                page.get_by_role("button", name="Sign in", exact=True).click()
                expect(page.locator("#login-gate")).to_be_hidden()
                return page

            allowed = open_after_login("workorders", "admin", "northbrook-admin")
            expect(allowed.get_by_role("heading", name="Work orders", exact=True)).to_be_visible()
            allowed.get_by_role("button", name="PM schedules", exact=True).click()
            allowed.get_by_role("button", name="New plan", exact=True).click()
            allowed.get_by_label("Trigger", exact=True).select_option("meter")
            for name in ("Meter interval", "Rollover value"):
                field = allowed.get_by_label(name, exact=True)
                field.fill("0")
                assert field.evaluate("(input) => input.validity.rangeUnderflow")
                field.fill("0.125")
                assert field.evaluate("(input) => input.validity.valid")
            rollover = allowed.get_by_label("Rollover value", exact=True)
            rollover.clear()
            assert rollover.evaluate("(input) => input.validity.valid")
            expect(allowed.get_by_label("Meter lead", exact=True)).to_have_attribute("min", "0")
            unknown = open_after_login("widgets", "admin", "northbrook-admin")
            expect(unknown.get_by_role("heading", name="Dashboard", exact=True)).to_be_visible()
            forbidden = open_after_login("workorders", "site-admin", "northbrook-sites")
            expect(forbidden.get_by_role("heading", name="Dashboard", exact=True)).to_be_visible()

            qr_requests = []
            forbidden.on("request", lambda request: qr_requests.append(request) if "/api/settings/public-url" in request.url else None)
            forbidden.get_by_role("button", name="Settings", exact=True).click()
            expect(forbidden.get_by_role("button", name="Add area", exact=True)).to_be_visible()
            expect(forbidden.get_by_role("heading", name="QR server address")).to_have_count(0)
            assert not qr_requests
    finally:
        server.should_exit = True


def test_notification_inbox_bell_and_mobile(tmp_path, unused_tcp_port, live_url):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")

    import httpx
    from playwright.sync_api import expect, sync_playwright

    server = _start_server(
        tmp_path / "notification-inbox.db", unused_tcp_port, auth_mode="users",
        bootstrap_admin_username="admin", bootstrap_admin_password="northbrook-admin", role="web",
    )
    url = f"http://127.0.0.1:{unused_tcp_port}"
    try:
        with httpx.Client(base_url=url) as api:
            response = api.post("/api/auth/login", json={"username": "admin", "password": "northbrook-admin"})
            api.headers["Authorization"] = "Bearer " + response.json()["token"]
            user = api.post("/api/users", json={"username": "pump-tech", "password": "northbrook-tech",
                                                "role": "technician"}).json()
            response = api.post("/api/notifications/rules", json={
                "type_key": "workorder.created", "channel_id": "nch_inbox", "audience": "user", "target": user["id"],
            })
            assert response.status_code == 201, response.text
            for title in ("Inspect P-101", "Lubricate P-101"):
                assert api.post("/api/work-orders", json={"title": title}).status_code == 201

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True)
            page = browser.new_page(viewport={"width": 390, "height": 840}, is_mobile=True, has_touch=True)
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto(url)
            page.locator("#login-user").fill("pump-tech")
            page.locator("#login-pass").fill("northbrook-tech")
            page.get_by_role("button", name="Sign in", exact=True).click()
            bell = page.get_by_role("button", name="Notifications, 2 unread")
            expect(bell).to_be_visible()
            bell.click()
            recent = page.get_by_role("region", name="Recent notifications")
            expect(recent.get_by_text("Lubricate P-101", exact=False)).to_be_visible()
            page.keyboard.press("Escape")
            expect(recent).to_be_hidden()
            expect(bell).to_be_focused()
            bell.click()
            recent.get_by_role("button", name="Mark read", exact=True).first.click()
            expect(page.get_by_role("button", name="Notifications, 1 unread")).to_be_visible()
            recent.get_by_role("link", name="Open inbox").click()
            inbox = page.locator("#inbox-page")
            expect(inbox.get_by_role("heading", name="Inbox")).to_be_focused()
            expect(inbox.locator(".inbox-item")).to_have_count(1)
            inbox.get_by_label("Inbox state").select_option("all")
            inbox.get_by_role("button", name="Apply filters").click()
            expect(inbox.locator(".inbox-item")).to_have_count(2)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            inbox.locator(".inbox-item").filter(has_text="Lubricate P-101").get_by_role("button", name="Archive").click()
            expect(inbox.locator(".inbox-item")).to_have_count(1)
            inbox.locator(".inbox-item").get_by_role("link", name="Work order created").click()
            expect(page.get_by_role("heading", name="Work orders", exact=True)).to_be_visible()
            expect(page.get_by_role("button", name="Notifications, 0 unread")).to_be_visible()
            page.locator("#logout-btn").click()
            expect(page.locator("#inbox-bell")).to_be_hidden()

            open_page = browser.new_page()
            open_page.goto(live_url)
            expect(open_page.get_by_role("heading", name="Dashboard")).to_be_visible()
            expect(open_page.locator("#inbox-bell")).to_be_hidden()
    finally:
        server.should_exit = True


def test_work_order_extension_panel_keyboard_and_blocked_save(tmp_path, unused_tcp_port):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")

    import httpx
    from playwright.sync_api import expect, sync_playwright

    server = _start_server(tmp_path / "orders.db", unused_tcp_port, role="web",
                           modules={"enabled": ["seam_work_order_ext"],
                                    "search_paths": [Path(__file__).with_name("modules")]})
    url = f"http://127.0.0.1:{unused_tcp_port}"
    try:
        with httpx.Client(base_url=url) as api:
            equipment = api.post("/api/equipment", json={"tag": "P-101"}).json()["id"]
            response = api.post("/api/work-orders", json={"title": "Inspect P-101", "equipment_id": equipment})
            assert response.status_code == 201, response.text
            unrelated = api.post("/api/work-orders", json={"title": "Service P-101", "equipment_id": equipment,
                                                            "work_type": "preventive"})
            assert unrelated.status_code == 201, unrelated.text

        with sync_playwright() as p:
            browser = p.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True)
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.goto(url + "/?view=workorders")
            expect(page.get_by_role("heading", name="Work orders", exact=True)).to_be_visible()
            page.get_by_text("Inspect P-101", exact=True).click()
            tabs = page.get_by_role("tablist", name="Work order")
            details = tabs.get_by_role("tab", name="Details")
            panel = tabs.get_by_role("tab", name="Comment check")
            expect(details).to_have_attribute("aria-selected", "true")
            details.focus()
            page.keyboard.press("ArrowRight")
            expect(panel).to_be_focused()
            expect(page.get_by_text("Comments recorded: 0")).to_be_visible()
            page.keyboard.press("ArrowLeft")
            expect(details).to_be_focused()
            page.locator("#wo-d-status").select_option("done")
            page.get_by_role("button", name="Save changes").click()
            expect(page.get_by_role("alert")).to_contain_text("Add a comment before completing.")
            expect(panel).to_have_attribute("aria-selected", "true")
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            details.click()
            expect(page.locator("#wo-d-status")).to_have_value("open")
            expect(page.get_by_role("alert")).to_have_count(0)

            page.get_by_role("button", name="All work orders").click()
            expect(page.locator("#wo-type")).to_be_visible()
            page.locator("#wo-type").select_option("preventive")
            expect(page.get_by_text("Inspect P-101", exact=True)).to_have_count(0)
            page.get_by_text("Service P-101", exact=True).click()
            expect(page.get_by_role("tablist", name="Work order")).to_have_count(0)
            expect(page.locator("#wo-d-type")).to_have_value("preventive")
            browser.close()
    finally:
        server.should_exit = True


def test_reliability_admin_library_on_mobile(tmp_path, unused_tcp_port):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")

    import httpx
    from playwright.sync_api import expect, sync_playwright

    server = _start_server(tmp_path / "reliability.db", unused_tcp_port, role="web", auth_mode="users",
                           bootstrap_admin_username="admin", bootstrap_admin_password="northbrook-pass")
    url = f"http://127.0.0.1:{unused_tcp_port}"
    try:
        with httpx.Client(base_url=url) as api:
            token = api.post("/api/auth/login", json={"username": "admin", "password": "northbrook-pass"}).json()["token"]
            response = api.post("/api/users", headers={"Authorization": f"Bearer {token}"},
                                json={"username": "lead", "role": "supervisor", "password": "northbrook-pass"})
            assert response.status_code == 201, response.text
        with sync_playwright() as p:
            browser = p.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(url)

            def sign_in(name):
                page.locator("#login-user").fill(name)
                page.locator("#login-pass").fill("northbrook-pass")
                page.get_by_role("button", name="Sign in", exact=True).click()
                expect(page.locator("#login-gate")).to_be_hidden()

            sign_in("admin")
            page.get_by_role("button", name="Failure codes", exact=True).click()
            library = page.locator("[data-rel-library]")
            expect(library.get_by_role("button", name="Problem")).to_have_attribute("aria-pressed", "true")
            page.set_viewport_size({"width": 390, "height": 844})
            starter = library.get_by_role("button", name="Load starter codes")
            starter.focus()
            page.keyboard.press("Enter")
            expect(library.locator("[data-library-status]")).to_have_text("Created 32, skipped 0.")
            library.get_by_role("button", name="Add code").click()
            library.get_by_label("Code", exact=True).fill("PUMP_GROUP")
            library.get_by_label("Label", exact=True).fill("Pump checks")
            library.get_by_role("button", name="Save", exact=True).click()
            expect(library.locator('[data-rel-code="PUMP_GROUP"]')).to_be_visible()
            library.get_by_role("button", name="Add code").click()
            library.get_by_label("Code", exact=True).fill("SEAL_CHECK")
            library.get_by_label("Label", exact=True).fill("Seal check")
            library.get_by_label("Parent group").select_option(label="PUMP_GROUP · Pump checks")
            library.get_by_role("button", name="Save", exact=True).click()
            child = library.locator('[data-rel-code="SEAL_CHECK"]')
            expect(child).to_be_visible()
            child.get_by_role("button", name="Deactivate").click()
            expect(child.get_by_text("Unavailable for selection · Inactive")).to_be_visible()
            page.once("dialog", lambda message: message.accept())
            child.get_by_role("button", name="Delete").click()
            expect(child).to_have_count(0)
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.set_viewport_size({"width": 1440, "height": 900})
            page.locator("#logout-btn").click()
            sign_in("lead")
            expect(page.get_by_role("button", name="PM schedules", exact=True)).to_be_visible()
            expect(page.get_by_role("button", name="Failure codes", exact=True)).to_have_count(0)
            browser.close()
    finally:
        server.should_exit = True


def test_reliability_failure_tab_and_close_out(tmp_path, unused_tcp_port):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")

    import httpx
    from playwright.sync_api import expect, sync_playwright

    server = _start_server(tmp_path / "failure.db", unused_tcp_port, role="web", auth_mode="users",
                           bootstrap_admin_username="admin", bootstrap_admin_password="northbrook-pass")
    url = f"http://127.0.0.1:{unused_tcp_port}"
    try:
        with httpx.Client(base_url=url) as api:
            def headers(name):
                token = api.post("/api/auth/login", json={"username": name, "password": "northbrook-pass"}).json()["token"]
                return {"Authorization": f"Bearer {token}"}

            admin = headers("admin")
            assert api.post("/api/users", headers=admin, json={
                "username": "operator", "password": "northbrook-pass", "role": "technician",
            }).status_code == 201
            machine = api.post("/api/equipment", headers=admin, json={"tag": "P-101"}).json()
            assert api.post("/api/reliability/codes", headers=admin, json={
                "dimension_key": "problem", "code": "LEAK", "label": "Seal leak",
            }).status_code == 201
            assert api.post("/api/work-orders", headers=headers("operator"), json={
                "title": "Inspect P-101", "equipment_id": machine["id"],
            }).status_code == 201

        with sync_playwright() as p:
            browser = p.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(url)

            def sign_in(name):
                page.locator("#login-user").fill(name)
                page.locator("#login-pass").fill("northbrook-pass")
                page.get_by_role("button", name="Sign in", exact=True).click()
                expect(page.locator("#login-gate")).to_be_hidden()

            sign_in("admin")
            page.get_by_role("button", name="Failure codes", exact=True).click()
            expect(page.get_by_label("Require failure details")).to_have_value("off")
            page.get_by_role("button", name="Require at completion", exact=True).click()
            expect(page.get_by_label("Require failure details")).to_have_value("done")
            page.locator("#logout-btn").click()
            sign_in("operator")
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto(url + "/?view=workorders")
            page.get_by_text("Inspect P-101", exact=True).click()
            page.locator("#wo-d-status").select_option("done")
            page.get_by_role("button", name="Save changes").click()
            tabs = page.get_by_role("tablist", name="Work order")
            failure = tabs.get_by_role("tab", name="Failure")
            expect(failure).to_have_attribute("aria-selected", "true")
            expect(page.locator(".wo-requirements[role=alert]")).to_contain_text("Record whether the equipment stopped")
            section = page.locator("[data-failure-details]")
            section.get_by_label("Did the equipment stop or lose its function?").select_option("yes")
            section.get_by_label("Problem (required at close-out)").select_option(label="LEAK · Seal leak")
            section.get_by_label("Note", exact=True).fill("Fictional seal check")
            submit = section.get_by_role("button", name="Save failure details")
            submit.focus()
            with page.expect_response(lambda response: response.request.method == "PUT"
                                      and "/api/reliability/work-orders/" in response.url) as saved:
                page.keyboard.press("Enter")
            assert saved.value.status == 200
            expect(section.get_by_label("Note", exact=True)).to_have_value("Fictional seal check")
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            tabs.get_by_role("tab", name="Details").click()
            page.locator("#wo-d-status").select_option("done")
            page.get_by_role("button", name="Save changes").click()
            expect(page.get_by_text("Comments", exact=True)).to_be_visible()
            expect(page.locator(".wo-requirements[role=alert]")).to_have_count(0)
            browser.close()
    finally:
        server.should_exit = True


def test_reliability_operations_reports(tmp_path, unused_tcp_port):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")

    import httpx
    from logentra_server import demo
    from playwright.sync_api import expect, sync_playwright

    server = _start_server(tmp_path / "reliability-reports.db", unused_tcp_port, role="web", auth_mode="users",
                           bootstrap_admin_username="admin", bootstrap_admin_password="northbrook-pass")
    url = f"http://127.0.0.1:{unused_tcp_port}"
    try:
        app = server.config.app
        with app.state.SessionLocal() as db:
            demo.load_demo(db, storage=app.state.storage, demo_mode=True)
        with httpx.Client(base_url=url) as api:
            session = api.post("/api/auth/login", json={"username": "admin", "password": "northbrook-pass"})
            headers = {"Authorization": "Bearer " + session.json()["token"]}
            for role in ("supervisor", "viewer"):
                response = api.post("/api/users", headers=headers,
                                    json={"username": role, "role": role, "password": "northbrook-pass"})
                assert response.status_code == 201, response.text

        with sync_playwright() as p:
            browser = p.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(url)

            def sign_in(role):
                page.locator("#login-user").fill(role)
                page.locator("#login-pass").fill("northbrook-pass")
                page.get_by_role("button", name="Sign in", exact=True).click()
                expect(page.locator("#login-gate")).to_be_hidden()

            sign_in("supervisor")
            nav = page.get_by_role("button", name="Reliability", exact=True)
            nav.focus()
            page.keyboard.press("Enter")
            screen = page.locator("[data-rel-summary]")
            expect(screen.locator("[data-summary]").get_by_text("P-101", exact=True)).to_be_visible()
            expect(screen.locator("[data-pareto]").get_by_text("Leak", exact=True)).to_be_visible()
            screen.get_by_label("Period").select_option("90")
            screen.get_by_label("Group by").select_option("month")
            screen.get_by_label("Rank by").select_option("downtime")
            screen.get_by_label("Equipment filter").select_option("eq_p101")
            expect(screen.get_by_role("button", name="P-101 seal leak repaired")).to_be_visible()
            expect(screen.locator("[data-months]").locator("tbody tr")).not_to_have_count(0)
            for name in ("metrics", "failures"):
                export = screen.get_by_role("link", name=f"Export CSV ({name})")
                expect(export).to_have_attribute("href", re.compile(r"from=.*&to=.*&equipment_id=eq_p101"))
            with page.expect_download() as download:
                screen.get_by_role("link", name="Export CSV (failures)").click()
            assert download.value.suggested_filename == "reliability-failures.csv"
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth"), page.evaluate("""
                [...document.querySelectorAll("*")].filter(element =>
                    element.getBoundingClientRect().right > innerWidth &&
                    !element.closest(".table-wrap")
                ).map(element => [element.tagName, element.className, element.getBoundingClientRect().right])
            """)
            screen.get_by_role("button", name="P-101 seal leak repaired").click()
            expect(page.get_by_role("heading", name="P-101 seal leak repaired")).to_be_visible()
            page.set_viewport_size({"width": 1440, "height": 900})
            page.goto(url + "/?view=reliability.summary")
            expect(screen.get_by_role("heading", name="Reliability", exact=True)).to_be_visible()
            page.locator("#logout-btn").click()
            sign_in("viewer")
            expect(nav).to_have_count(0)
            browser.close()
    finally:
        server.should_exit = True


def test_spares_catalog_and_setup_on_mobile(tmp_path, unused_tcp_port):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")

    import httpx
    from playwright.sync_api import expect, sync_playwright

    server = _start_server(tmp_path / "spares.db", unused_tcp_port, role="web", auth_mode="users",
                           bootstrap_admin_username="admin", bootstrap_admin_password="northbrook-pass")
    url = f"http://127.0.0.1:{unused_tcp_port}"
    try:
        with httpx.Client(base_url=url) as api:
            login = api.post("/api/auth/login", json={"username": "admin", "password": "northbrook-pass"})
            headers = {"Authorization": "Bearer " + login.json()["token"]}
            for name, role in (("lead", "supervisor"), ("tech", "technician"), ("viewer", "viewer")):
                result = api.post("/api/users", headers=headers,
                                  json={"username": name, "role": role, "password": "northbrook-pass"})
                assert result.status_code == 201, result.text
            site = api.post("/api/sites", headers=headers,
                            json={"name": "Northbrook Works", "areas": [{"name": "Pump House"}]})
            assert site.status_code == 201, site.text
            equipment = api.post("/api/equipment", headers=headers, json={"tag": "P-101"})
            assert equipment.status_code == 201, equipment.text
            equipment_id = equipment.json()["id"]

        with sync_playwright() as p:
            browser = p.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(url)
            nav = page.get_by_role("button", name="Spare parts", exact=True)
            admin = page.get_by_role("button", name="Spare parts setup", exact=True)

            def sign_in(username):
                page.locator("#login-user").fill(username)
                page.locator("#login-pass").fill("northbrook-pass")
                page.get_by_role("button", name="Sign in", exact=True).click()
                expect(page.locator("#login-gate")).to_be_hidden()

            sign_in("admin")
            expect(nav).to_be_visible()
            admin.focus()
            page.keyboard.press("Enter")
            setup = page.locator('[data-spares="setup"]')
            expect(setup.get_by_label("Negative stock")).to_have_value("allow")
            setup.get_by_role("button", name="Check integrity").click()
            expect(setup.get_by_text("Balances match the ledger.")).to_be_visible()
            setup.get_by_role("button", name="Add storeroom").click()
            setup.get_by_label("Storeroom code").fill("MAIN")
            setup.get_by_label("Name", exact=True).fill("Main")
            setup.get_by_role("button", name="Save", exact=True).click()
            expect(setup.get_by_role("cell", name="MAIN", exact=True)).to_be_visible()
            setup.get_by_role("button", name="Add storeroom").click()
            expect(setup.get_by_label("Storeroom code")).to_be_focused()
            setup.get_by_label("Storeroom code").fill("pump-crib")
            setup.get_by_label("Name", exact=True).fill("Pump crib")
            setup.get_by_label("Site", exact=True).select_option(label="Northbrook Works")
            setup.get_by_label("Area", exact=True).select_option(label="Pump House")
            setup.get_by_role("button", name="Save", exact=True).click()
            expect(setup.get_by_role("cell", name="PUMP-CRIB", exact=True)).to_be_visible()
            setup.get_by_role("button", name="Add unit").click()
            setup.get_by_label("Unit code").fill("roll")
            setup.get_by_label("Label", exact=True).fill("Roll")
            setup.get_by_label("Decimals").fill("2")
            setup.get_by_role("button", name="Save", exact=True).click()
            expect(setup.get_by_role("cell", name="Roll", exact=True)).to_be_visible()
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.set_viewport_size({"width": 1440, "height": 900})
            page.locator("#logout-btn").click()

            sign_in("lead")
            expect(admin).to_have_count(0)
            nav.click()
            catalog = page.locator('[data-spares="parts"]')
            catalog.get_by_role("button", name="New part").click()
            catalog.get_by_label("Part number", exact=True).fill("P-101-SEAL")
            catalog.get_by_label("Name", exact=True).fill("Seal kit")
            catalog.get_by_label("Unit", exact=True).select_option("roll")
            catalog.get_by_role("button", name="Save", exact=True).click()
            expect(catalog.get_by_role("cell", name="P-101-SEAL", exact=True)).to_be_visible()
            catalog.get_by_role("button", name="Edit", exact=True).click()
            catalog.get_by_label("Name", exact=True).fill("Mechanical seal")
            catalog.get_by_role("button", name="Save", exact=True).click()
            expect(catalog.get_by_role("cell", name="Mechanical seal", exact=True)).to_be_visible()
            def action(name):
                return catalog.get_by_role("button", name=name, exact=True)

            action("Details").focus()
            page.keyboard.press("Enter")
            action("Link equipment").click()
            catalog.get_by_label("Equipment", exact=True).select_option(equipment_id)
            catalog.get_by_label("Note", exact=True).fill("Pump House seal")
            action("Save").click()
            expect(catalog.get_by_role("cell", name="Pump House seal")).to_be_visible()
            action("Edit note").click()
            catalog.get_by_label("Note", exact=True).fill("Updated seal link")
            action("Save").click()
            expect(catalog.get_by_role("cell", name="Updated seal link")).to_be_visible()
            action("Close details").click()
            catalog.get_by_label("Equipment filter").select_option(equipment_id)
            action("Apply filters").click()
            expect(catalog.get_by_role("link", name="Export CSV")).to_have_attribute(
                "href", re.compile(r"/api/spares/parts.csv\?.*equipment_id=" + equipment_id))
            with page.expect_download() as download:
                catalog.get_by_role("link", name="Export CSV").click()
            assert download.value.suggested_filename == "parts.csv"
            action("Details").click()
            action("Unlink").click()
            expect(catalog.get_by_text("No equipment linked.")).to_be_visible()
            action("Close details").click()
            catalog.get_by_label("Equipment filter").select_option("")
            action("Apply filters").click()
            action("Stock").focus()
            page.keyboard.press("Enter")
            expect(catalog.get_by_role("link", name="Export CSV")).to_have_attribute("href", re.compile("/api/spares/stock.csv"))
            for title, amount, after in (("Receive", "6", "6.00"), ("Adjust", "-1", "5.00"),
                                         ("Transfer", "2", "3.00"), ("Count", "4", "4.00")):
                action(title).click()
                if title == "Transfer":
                    catalog.get_by_label("To storeroom").select_option(index=1)
                catalog.get_by_label("Counted quantity" if title == "Count" else "Quantity", exact=True).fill(amount)
                action("Save").click()
                expect(catalog.get_by_role("cell", name=after + " roll", exact=True)).to_be_visible()
            catalog.get_by_label("Minimum", exact=True).first.fill("5")
            action("Save levels").first.click()
            expect(catalog.get_by_role("cell", name="Below minimum", exact=True)).to_be_visible()
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            action("Movements").click()
            expect(catalog.get_by_role("link", name="Export CSV")).to_have_attribute("href", re.compile("/api/spares/movements.csv"))
            expect(catalog.get_by_role("cell", name="4.00", exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.set_viewport_size({"width": 1440, "height": 900})
            action("Parts").click()
            catalog.get_by_role("button", name="Retire", exact=True).click()
            expect(catalog.get_by_role("cell", name="Retired", exact=True)).to_be_visible()
            catalog.get_by_label("Search parts").fill("unmatched")
            catalog.get_by_label("Search parts").press("Enter")
            expect(catalog.get_by_text("No parts match these filters.")).to_be_visible()
            catalog.get_by_label("Search parts").fill("p-101")
            catalog.get_by_label("Search parts").press("Enter")
            expect(catalog.get_by_role("cell", name="Mechanical seal", exact=True)).to_be_visible()
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.set_viewport_size({"width": 1440, "height": 900})
            page.locator("#logout-btn").click()

            sign_in("tech")
            nav.click()
            expect(catalog.get_by_role("cell", name="Mechanical seal", exact=True)).to_be_visible()
            expect(catalog.get_by_role("button", name="New part")).to_have_count(0)
            expect(catalog.get_by_role("button", name="Edit")).to_have_count(0)
            page.locator("#logout-btn").click()
            sign_in("viewer")
            expect(nav).to_have_count(0)
            expect(admin).to_have_count(0)
            browser.close()
    finally:
        server.should_exit = True


def test_work_order_spares_panel(tmp_path, unused_tcp_port):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")

    import httpx
    from playwright.sync_api import expect, sync_playwright

    server = _start_server(tmp_path / "work-order-spares.db", unused_tcp_port, role="web")
    url = f"http://127.0.0.1:{unused_tcp_port}"
    try:
        with httpx.Client(base_url=url) as api:
            order = api.post("/api/work-orders", json={"title": "Inspect P-101"})
            assert order.status_code == 201
            wid = order.json()["id"]
            assert api.post("/api/spares/parts", json={
                "part_number": "SEAL-P101", "name": "Seal", "unit_code": "ea",
            }).status_code == 201
            assert api.post("/api/spares/storerooms", json={"code": "MAIN", "name": "Main"}).status_code == 201
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"))
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.goto(url + "/?view=workorders")
            page.get_by_text("Inspect P-101", exact=True).click()
            tab = page.get_by_role("tab", name="Parts", exact=True)
            tab.focus()
            page.keyboard.press("Enter")
            panel = page.locator("[data-work-order-parts]")
            panel.get_by_role("button", name="Add part").click()
            expect(panel.get_by_label("Storeroom")).to_have_value(re.compile("sto_"))
            panel.get_by_label("Quantity").fill("2")
            panel.get_by_role("button", name="Save", exact=True).click()
            expect(panel.get_by_role("cell", name="2 ea")).to_be_visible()
            expect(panel.get_by_role("status")).to_have_text("Negative stock")
            panel.get_by_role("button", name="Return", exact=True).click()
            panel.get_by_label("Quantity").fill("1")
            panel.get_by_role("button", name="Save", exact=True).click()
            expect(panel.get_by_role("cell", name="1 ea")).to_be_visible()
            panel.get_by_text("Part history", exact=True).click()
            history = panel.get_by_role("table").last
            expect(history.get_by_role("cell", name="return", exact=True)).to_be_visible()
            expect(history.get_by_role("cell", name="issue", exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            with httpx.Client(base_url=url) as api:
                assert api.patch(f"/api/work-orders/{wid}", json={"status": "done"}).status_code == 200
                assert api.patch(f"/api/work-orders/{wid}", json={"status": "closed"}).status_code == 200
            page.reload()
            page.get_by_text("Inspect P-101", exact=True).click()
            page.get_by_role("tab", name="Parts", exact=True).click()
            expect(panel.get_by_role("status")).to_contain_text("Parts are read-only")
            expect(panel.get_by_role("button", name="Add part")).to_have_count(0)
            expect(panel.get_by_role("button", name="Return", exact=True)).to_have_count(0)
            browser.close()
    finally:
        server.should_exit = True
