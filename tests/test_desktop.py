from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

import pytest

from logentra_server import config, desktop
from logentra_server.branding import APP_VERSION


def test_data_dir():
    windows = PureWindowsPath(r"C:\Users\Operator\AppData\Local")
    assert desktop.data_dir({"LOCALAPPDATA": str(windows)}) == windows / "Logentra"
    override = PureWindowsPath(r"D:\Plant data")
    assert desktop.data_dir({"LOGENTRA_DESKTOP_DATA_DIR": str(override)}) == override
    with pytest.raises(ValueError, match="LOCALAPPDATA"):
        desktop.data_dir({})
    with pytest.raises(ValueError, match="absolute"):
        desktop.data_dir({"LOGENTRA_DESKTOP_DATA_DIR": "relative"})


def test_desktop_environment():
    directory = PureWindowsPath(r"C:\Plant data\Logentra")
    normal, removed = desktop.desktop_environment(directory, demo=False)
    assert normal["LOGENTRA_DATABASE_URL"] == "sqlite:///C:/Plant data/Logentra/logentra.db"
    assert normal["LOGENTRA_ATTACHMENTS_DIR"] == str(directory / "attachments")
    assert normal["LOGENTRA_CONFIG"] == str(directory / "config.yaml")
    assert normal["LOGENTRA_ROLE"] == "all" and normal["LOGENTRA_WORKERS"] == "1"
    assert {"LOGENTRA_API_KEY", "LOGBOOK_API_KEY"} == set(removed)
    demo, removed = desktop.desktop_environment(directory, demo=True)
    assert demo == {key: normal[key] for key in ("LOGENTRA_CONFIG", "LOGENTRA_HOST", "LOGENTRA_OPEN_BROWSER")}
    assert {"LOGENTRA_DATABASE_URL", "LOGBOOK_DATABASE_URL", "LOGENTRA_ATTACHMENTS_DIR"} == set(removed)


def test_windows_path_containment():
    install = PureWindowsPath(r"C:\Users\Operator\Programs\Logentra")
    assert desktop.is_inside(PureWindowsPath(r"c:\users\OPERATOR\programs\Logentra\data.db"), install)
    assert desktop.is_inside(install, install)
    assert desktop.is_inside(install.parent / "other" / ".." / "Logentra" / "data.db", install)
    assert not desktop.is_inside(install / ".." / "Logentra2" / "data.db", install)
    assert not desktop.is_inside(install / ".." / "outside.db", install)
    with pytest.raises(ValueError, match="inside the install directory"):
        desktop.guard_data_paths(install / "data", install)
    desktop.guard_data_paths(install.parent / "Logentra2", install)


def test_guard_rejects_attachment_symlink_into_bundle(tmp_path):
    install = tmp_path / "Programs" / "Logentra"
    install.mkdir(parents=True)
    data = tmp_path / "Logentra"
    data.mkdir()
    (data / "attachments").symlink_to(install, target_is_directory=True)
    with pytest.raises(ValueError, match="attachments"):
        desktop.guard_data_paths(data, install)


def test_choose_port_preferred_and_fallback():
    assert desktop.choose_port(8787, range(8788, 8797), lambda _: True) == 8787
    assert desktop.choose_port(8787, range(8788, 8797), lambda port: port == 8796) == 8796
    with pytest.raises(ValueError, match="No free loopback port"):
        desktop.choose_port(8787, range(8788, 8797), lambda _: False)


def test_mode_port_ranges_and_explicit_precedence():
    assert desktop.port_for({}, None, demo=False, is_free=lambda _: True) == 8787
    assert desktop.port_for({}, None, demo=True, is_free=lambda port: port == 8806) == 8806
    assert desktop.port_for({}, 8123, demo=True, is_free=lambda _: True) == 8123
    assert desktop.port_for({"LOGENTRA_PORT": "9000"}, 8123, demo=False, is_free=lambda _: True) == 9000
    with pytest.raises(ValueError, match="No free"):
        desktop.port_for({"LOGENTRA_PORT": "9000"}, None, demo=False, is_free=lambda port: port != 9000)
    for invalid in ("abc", "0", "65536"):
        with pytest.raises(ValueError, match="port|PORT"):
            desktop.port_for({"LOGENTRA_PORT": invalid}, None, demo=True, is_free=lambda _: True)


def test_instance_round_trip_and_clear(tmp_path):
    path = tmp_path / "instance.json"
    assert desktop.read_instance(path) is None
    now = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    desktop.write_instance(path, pid=99, port=8791, now=now)
    assert desktop.read_instance(path) == {
        "pid": 99, "port": 8791, "version": APP_VERSION, "started_at": now.isoformat(),
    }
    desktop.write_instance(path, pid=100, port=8792, now=now)
    assert desktop.read_instance(path)["pid"] == 100
    path.write_text("{", encoding="utf-8")
    assert desktop.read_instance(path) is None
    desktop.clear_instance(path)
    desktop.clear_instance(path)
    assert not path.exists()


@pytest.mark.parametrize(("health", "expected"), [
    (None, None),
    ({"ok": True, "product": "Other", "demo": False}, None),
    ({"ok": True, "product": "Logentra OS", "demo": True}, None),
    ({"ok": True, "product": "Logentra OS"}, None),
    ({"ok": False, "product": "Logentra OS", "demo": False}, None),
    ({"ok": True, "product": "Logentra OS", "demo": False}, "http://127.0.0.1:8787/"),
])
def test_existing_instance_response(health, expected):
    assert desktop.existing_instance(lambda: {"port": 8787}, lambda _: health) == expected


def test_existing_instance_skips_missing_or_invalid_port():
    def unexpected(_):
        pytest.fail("must not probe an invalid port")

    for value in (None, {}, {"port": "8787"}, {"port": True}, {"port": 65536}):
        assert desktop.existing_instance(lambda: value, unexpected) is None


def test_backup_uses_sqlite_and_keeps_five(tmp_path):
    db = tmp_path / "logentra.db"
    backups = tmp_path / "backups"
    now = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
    assert desktop.backup_before_migration(db, backups, APP_VERSION, now) is None
    assert not backups.exists()
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE equipment (tag TEXT)")
        connection.execute("INSERT INTO equipment VALUES ('P-101')")
        connection.execute("CREATE TABLE alembic_version (version_num TEXT)")
        connection.execute("INSERT INTO alembic_version VALUES ('old')")
    connection.close()

    for minute in range(6):
        made = desktop.backup_before_migration(db, backups, APP_VERSION, now.replace(minute=minute), head="new")
    assert made.name == f"logentra-20261201T100500Z-before-{APP_VERSION}.db"
    with sqlite3.connect(made) as copy:
        assert copy.execute("SELECT tag FROM equipment").fetchall() == [("P-101",)]
    copy.close()
    assert len(list(backups.glob("*.db"))) == 5
    assert not (backups / f"logentra-20261201T100000Z-before-{APP_VERSION}.db").exists()
    assert desktop.backup_before_migration(db, backups, APP_VERSION, now, head="old") is None


def test_sqlite_drive_absolute_and_other_url_handling(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    urls = ["sqlite:///C:/Users/Operator/logentra.db", r"sqlite:///C:\Users\Operator\logentra.db",
            "sqlite:////var/local/logentra.db", "sqlite:///:memory:", "postgresql://user@localhost/db"]
    for url in urls:
        assert config.Settings(database_url=url).sqlalchemy_url == url
    assert not list(tmp_path.iterdir())

    relative = config.Settings(database_url="sqlite:///data/logentra.db")
    assert relative.sqlalchemy_url == "sqlite:///" + str(tmp_path / "data/logentra.db")
    assert (tmp_path / "data").is_dir()


@pytest.mark.parametrize("demo", [False, True])
def test_program_paths_and_instance_lifetime(tmp_path, monkeypatch, demo):
    data = tmp_path / "Logentra"
    install = tmp_path / "Programs" / "Logentra"
    fake_env = {name: "configured" for name in desktop.DEMO_OVERRIDES}
    monkeypatch.setattr(desktop.os, "environ", fake_env)
    monkeypatch.setattr(desktop, "port_is_free", lambda _: True)

    def run_server(port, directory, *, demo, no_browser):
        assert directory == data and no_browser
        assert port == (8797 if demo else 8787)
        instance = desktop.read_instance(directory / "instance.json")
        if demo:
            assert instance is None
            assert set(desktop.DEMO_OVERRIDES).isdisjoint(fake_env)
        else:
            assert instance["port"] == port
            assert fake_env["LOGENTRA_DATABASE_URL"] == "sqlite:///" + (data / "logentra.db").as_posix()

    monkeypatch.setattr(desktop, "run_server", run_server)
    desktop.run_desktop(Path(data), install, demo=demo, no_browser=True, port=None)
    assert not (data / "instance.json").exists()
