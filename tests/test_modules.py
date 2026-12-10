import os
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, make_url, text

import run
from logentra_server import modules
from logentra_server.app import create_app
from logentra_server.auth import ALL_PERMISSIONS, BUILTIN_ROLES, PERMISSIONS, known_permissions
from logentra_server.bus import get_bus
from logentra_server.config import Settings, load_settings
from logentra_server.database import (
    MigrationRequired, alembic_config, make_engine, migration_revisions, require_current_revision, run_migrations,
)
from logentra_server.desktop import backup_before_migration
from logentra_server.route_policies import ROUTE_POLICIES, all_route_policies, policy_for
from test_authz_inventory import mounted_methods

ROOT = Path(__file__).resolve().parents[1]
SEARCH_PATH = Path(__file__).with_name("modules")
PERMISSION = "seam_sample.read"
ENTRY_PATH = "/api/seam_sample/entries"
CORE_HEAD = "0018_notification_presets"
SAMPLE_HEAD = "seam_sample_0001"


@pytest.fixture(autouse=True)
def module_registry():
    with modules.use_modules(Settings(modules={"enabled": []})):
        yield


@pytest.fixture
def enabled(settings):
    settings.modules.enabled = ["seam_sample"]
    settings.modules.search_paths = [SEARCH_PATH]
    return settings


def browser(app):
    return TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))


def test_module_enablement_and_environment(settings, monkeypatch, tmp_path):
    settings.modules.enabled = []
    assert modules.load(settings) == ()
    settings.modules.search_paths = [SEARCH_PATH]
    assert modules.load(settings) == ()
    locations = ScriptDirectory.from_config(alembic_config()).version_locations
    assert [Path(path).parent.name for path in locations] == ["migrations"]
    settings.modules.enabled = ["seam_sample"]
    settings.modules.search_paths = []
    with pytest.raises(ValueError, match="Unknown enabled module: seam_sample"):
        modules.load(settings)
    assert modules.current() == ()
    settings.modules.enabled = ["Bad-Name"]
    with pytest.raises(ValueError, match="Invalid enabled module name"):
        modules.load(settings)

    config = tmp_path / "server.yaml"
    config.write_text("modules:\n  enabled: [disabled]\n  search_paths: []\n", encoding="utf-8")
    monkeypatch.setenv("LOGENTRA_MODULES", " seam_sample, ,")
    monkeypatch.setenv("LOGENTRA_MODULES_PATH", f" {SEARCH_PATH}, ")
    loaded_settings = load_settings(config)
    with modules.use_modules(loaded_settings) as enabled_modules:
        assert [manifest.name for manifest in enabled_modules] == ["seam_sample"]
        assert modules.load(loaded_settings) is enabled_modules
        assert modules.current() is enabled_modules
    assert modules.current() == ()


def test_enabled_app_hooks_and_default_reset(enabled, tmp_path):
    app = create_app(enabled)
    configured_bus = get_bus()
    manifest, = modules.current()
    assert modules.load(enabled) is modules.current()
    assert get_bus() is configured_bus
    assert known_permissions() == ALL_PERMISSIONS | {PERMISSION}
    assert policy_for("GET", ENTRY_PATH) == manifest.route_policies[("GET", ENTRY_PATH)]
    mounted = [(method, path) for method, path, _ in mounted_methods(app.routes)]
    assert len(mounted) == len(set(mounted))
    assert set(mounted) == all_route_policies().keys()
    assert policy_for("GET", "/modules/seam_sample").kind == "public"
    assert policy_for("GET", "/api/unknown") is None

    with browser(app) as client:
        assert client.get("/api/auth/permissions").json()["permissions"] == [*PERMISSIONS, PERMISSION]
        assert client.get(ENTRY_PATH).json() == {"entries": [{"kind": "job", "subject": "started"}]}
        assert client.get("/modules/seam_sample/entries.js").status_code == 200
        assert client.get("/api/bootstrap").json()["modules"] == [{
            "name": "seam_sample", "slot": "operations", "view": "seam_sample.entries",
            "label": "Inspection sample", "permission": PERMISSION, "script": "/modules/seam_sample/entries.js",
        }]
        assert client.post("/api/demo").status_code == 200
        response = client.post("/api/readings", json={"equipment_id": "eq_p101", "parameter": "flow", "value": 50})
        assert response.status_code == 201, response.text
        identifier, = response.json()["ids"]
        rows = client.get(ENTRY_PATH).json()["entries"]
        assert [row for row in rows if row["kind"] == "demo"] == [
            {"kind": "demo", "subject": "P-101 at Northbrook Works"},
        ]
        assert {"kind": "reading", "subject": identifier} in rows

    engine = make_engine(enabled.sqlalchemy_url)
    try:
        with engine.connect() as conn:
            jobs = conn.execute(text("SELECT subject FROM seam_sample_entries WHERE kind = 'job' ORDER BY subject"))
            assert list(jobs.scalars()) == ["started", "stopped"]
    finally:
        engine.dispose()

    default = Settings(database_url=f"sqlite:///{tmp_path / 'default.db'}", attachments_dir=tmp_path / "default-files",
                       modules={"enabled": [], "search_paths": [SEARCH_PATH]})
    with browser(create_app(default)) as client:
        assert modules.current() == ()
        assert get_bus() is not configured_bus
        assert client.get("/api/bootstrap").json()["modules"] == []
        assert client.get("/api/auth/permissions").json()["permissions"] == PERMISSIONS
        assert client.get(ENTRY_PATH).status_code == 404
        assert client.get("/modules/seam_sample/entries.js").status_code == 404
        assert client.post("/api/demo").status_code == 200
        assert not inspect(client.app.state.engine).has_table("seam_sample_entries")
        assert all_route_policies() == ROUTE_POLICIES
        assert known_permissions() == ALL_PERMISSIONS
        require_current_revision(client.app.state.engine)


def test_users_permissions_and_web_role(enabled):
    enabled.role = "web"
    enabled.auth_mode = "users"
    enabled.bootstrap_admin_username = "operator_admin"
    enabled.bootstrap_admin_password = "fictional-passphrase"
    with browser(create_app(enabled)) as client:
        response = client.post("/api/auth/login", json={
            "username": enabled.bootstrap_admin_username, "password": enabled.bootstrap_admin_password,
        })
        assert response.status_code == 200, response.text
        token = response.json()["token"]
        admin = {"Authorization": f"Bearer {token}"}
        assert PERMISSION in response.json()["user"]["permissions"]
        assert client.get(ENTRY_PATH, headers=admin).json() == {"entries": []}
        assert client.get(ENTRY_PATH).status_code == 401
        roles = {row["name"]: row for row in client.get("/api/roles", headers=admin).json()}
        assert set(roles["admin"]["permissions"]) == ALL_PERMISSIONS | {PERMISSION}
        for name in ("viewer", "technician", "ingest"):
            assert roles[name]["permissions"] == list(BUILTIN_ROLES[name][1])
        user = client.post("/api/users", headers=admin, json={
            "username": "operator_viewer", "password": "fictional-passphrase", "role": "viewer",
        })
        assert user.status_code == 201, user.text
        response = client.post("/api/auth/login", json={
            "username": "operator_viewer", "password": "fictional-passphrase",
        })
        assert response.status_code == 200, response.text
        viewer = {"Authorization": f"Bearer {response.json()['token']}"}
        assert client.get(ENTRY_PATH, headers=viewer).status_code == 403
        assert client.get("/api/bootstrap", headers=viewer).json()["modules"] == []


@pytest.fixture(params=["sqlite", "postgresql"])
def database_url(request, db_url):
    if request.param == "sqlite":
        yield db_url
        return

    source = os.environ.get("LOGENTRA_TEST_POSTGRES")
    if not source:
        pytest.skip("Set LOGENTRA_TEST_POSTGRES for module migration verification")
    name = f"modules_{uuid4().hex}"
    admin = create_engine(source, isolation_level="AUTOCOMMIT", hide_parameters=True)
    try:
        with admin.connect() as conn:
            conn.exec_driver_sql(f"CREATE DATABASE {name}")
        try:
            yield make_url(source).set(database=name).render_as_string(hide_password=False)
        finally:
            with admin.connect() as conn:
                conn.exec_driver_sql(f"DROP DATABASE {name} WITH (FORCE)")
    finally:
        admin.dispose()


def test_module_migrations(database_url, enabled, monkeypatch, capsys):
    enabled.database_url = database_url
    engine = make_engine(database_url)
    try:
        assert migration_revisions(engine) == (set(), {CORE_HEAD})
        run_migrations(engine)
        assert migration_revisions(engine) == ({CORE_HEAD}, {CORE_HEAD})
        assert not inspect(engine).has_table("seam_sample_entries")

        cfg = alembic_config(settings=enabled)
        assert set(ScriptDirectory.from_config(cfg).get_heads()) == {CORE_HEAD, SAMPLE_HEAD}
        assert cfg.attributes["module_metadata"] == (modules.current()[0].metadata,)
        with pytest.raises(MigrationRequired, match=f"expected {CORE_HEAD}, {SAMPLE_HEAD}"):
            require_current_revision(engine)
        monkeypatch.setattr(run, "load_settings", lambda: enabled)
        assert run._migrate(["--check"]) == 1
        assert run._migrate([]) == 0
        assert run._migrate(["--check"]) == 0
        assert f"Head revision: {CORE_HEAD}, {SAMPLE_HEAD}" in capsys.readouterr().out
        assert migration_revisions(engine) == ({CORE_HEAD, SAMPLE_HEAD}, {CORE_HEAD, SAMPLE_HEAD})
        require_current_revision(engine)
        assert inspect(engine).has_table("seam_sample_entries")
    finally:
        engine.dispose()


def test_guide_with_enabled_modules(enabled, tmp_path, monkeypatch):
    from scripts import build_guide

    monkeypatch.setenv("LOGENTRA_MODULES", enabled.modules.enabled[0])
    monkeypatch.setenv("LOGENTRA_MODULES_PATH", str(SEARCH_PATH))
    monkeypatch.setattr(sys, "argv", ["build_guide.py", "--include-modules", "--output", str(tmp_path)])
    assert build_guide.main() == 0
    assert "P-101 at Northbrook Works" in (tmp_path / "seam-sample.html").read_text(encoding="utf-8")
    assert 'href="seam-sample.html"' in (tmp_path / "index.html").read_text(encoding="utf-8")
    assert not (ROOT / "site/guide/seam-sample.html").exists()


def test_desktop_compares_unordered_heads(tmp_path):
    from datetime import datetime, timezone

    db_path = tmp_path / "logentra.db"
    engine = make_engine(f"sqlite:///{db_path}")
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE alembic_version (version_num TEXT PRIMARY KEY)")
            conn.execute(text("INSERT INTO alembic_version VALUES (:revision)"),
                         [{"revision": SAMPLE_HEAD}, {"revision": CORE_HEAD}])
        now = datetime(2026, 11, 22, 8, tzinfo=timezone.utc)
        backups = tmp_path / "backups"
        assert backup_before_migration(db_path, backups, "test", now, head={CORE_HEAD, SAMPLE_HEAD}) is None
        assert backup_before_migration(db_path, backups, "test", now, head={CORE_HEAD}).is_file()
    finally:
        engine.dispose()


def test_module_sidebar_and_registered_view(enabled, tmp_path):
    if os.environ.get("PLAYWRIGHT_SKIP") == "1":
        pytest.skip("PLAYWRIGHT_SKIP=1")

    from socket import AF_INET, SOCK_STREAM, socket
    from threading import Thread
    from time import monotonic, sleep

    import uvicorn
    from playwright.sync_api import expect, sync_playwright

    default = Settings(database_url=f"sqlite:///{tmp_path / 'sidebar.db'}", attachments_dir=tmp_path / "sidebar",
                       modules={"enabled": []})
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"))
        try:
            for settings in (enabled, default):
                app = create_app(settings)
                with socket(AF_INET, SOCK_STREAM) as server_socket:
                    server_socket.bind(("127.0.0.1", 0))
                    port = server_socket.getsockname()[1]
                    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
                    thread = Thread(target=server.run, kwargs={"sockets": [server_socket]}, daemon=True)
                    thread.start()
                    try:
                        deadline = monotonic() + 10
                        while not server.started and thread.is_alive() and monotonic() < deadline:
                            sleep(0.05)
                        assert server.started
                        page = chromium.new_page()
                        try:
                            page.goto(f"http://127.0.0.1:{port}/")
                            operations = page.locator("#module-nav-operations")
                            expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()
                            if settings is enabled:
                                operations.get_by_role("button", name="Inspection sample").click()
                                expect(page.locator("#view").get_by_text("Fictional equipment P-101 at Northbrook Works.")).to_be_visible()
                            else:
                                expect(operations.locator("button")).to_have_count(0)
                                expect(page.locator("#module-nav-admin button")).to_have_count(0)
                                assert operations.evaluate("(slot) => getComputedStyle(slot).display") == "contents"
                        finally:
                            page.close()
                    finally:
                        server.should_exit = True
                        thread.join(timeout=10)
        finally:
            chromium.close()
