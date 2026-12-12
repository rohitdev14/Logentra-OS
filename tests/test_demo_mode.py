from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from logentra_server import config, demo_mode, storage
from logentra_server.app import create_app
from logentra_server.models import Setting

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def config_path(monkeypatch, tmp_path):
    for name in os.environ:
        if name.startswith(("LOGENTRA_", "LOGBOOK_")):
            monkeypatch.delenv(name)
    path = tmp_path / "absent-config.yaml"
    monkeypatch.setenv("LOGENTRA_CONFIG", str(path))
    return path


def cli(*args):
    return subprocess.run(
        [sys.executable, str(ROOT / "run.py"), *args], cwd=ROOT,
        capture_output=True, text=True, timeout=15,
    )


@pytest.mark.parametrize("has_existing_data", [False, True])
def test_demo_database_and_attachments_are_isolated(config_path, monkeypatch, tmp_path, has_existing_data):
    fake_root = tmp_path / "app"
    real_data = fake_root / "data"
    monkeypatch.setattr(config, "ROOT", fake_root)
    monkeypatch.setattr(storage, "ROOT", fake_root)
    canaries = {
        real_data / "logentra.db": b"existing database",
        real_data / "logbook.db": b"legacy database",
        real_data / "attachments" / "file.pdf": b"existing attachment",
    }
    if has_existing_data:
        for path, content in canaries.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        monkeypatch.setenv("TMPDIR", str(real_data))
        monkeypatch.setattr(tempfile, "tempdir", None)
        data_mtime = real_data.stat().st_mtime_ns
    timestamps = {path: path.stat().st_mtime_ns for path in canaries if path.exists()}

    config_path.write_text(
        "database_url: sqlite:///data/logentra.db\nattachments_dir: data/attachments\n"
        "host: localhost\nport: 8990\ntimezone: America/Chicago\n"
        "auto_migrate: 'off'\nworkers: 4\napi_key: unused\n"
        "mqtt: {enabled: true}\noutbound_webhooks: [{url: 'https://example.invalid/'}]\n",
        encoding="utf-8",
    )
    preferences = demo_mode.demo_preferences(None, None)
    with demo_mode.demo_session(preferences) as settings:
        temporary = settings.attachments_dir.parent
        assert not temporary.is_relative_to(real_data)
        assert Path(make_url(settings.sqlalchemy_url).database) == temporary / "logentra.db"
        assert settings.attachments_dir == temporary / "attachments"
        assert any(settings.attachments_dir.rglob("*.pdf"))
        assert (settings.host, settings.port, settings.timezone) == ("localhost", 8990, "America/Chicago")
        assert settings.auto_migrate == "on" and settings.workers == 1 and settings.role == "all"
        assert not settings.api_key and not settings.mqtt.enabled and not settings.outbound_webhooks

        app = create_app(settings)
        with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
            health = client.get("/api/health").json()
            assert health["demo"] is True and health["auth_mode"] == "open" and health["backend"] == "sqlite"
            bootstrap = client.get("/api/bootstrap").json()
            assert bootstrap["meta"]["demo"] is True
            assert bootstrap["logs"] and bootstrap["records"]
            assert "Northbrook Works" in client.get("/api/sites").text
            assert any(item["tag"] == "P-101" for item in bootstrap["equipment"])
            orders = client.get("/api/work-orders").json()["items"]
            assert any(order["source"] == "demo" and order["work_type"] == "corrective" for order in orders)
            assert len(client.get("/api/reliability/codes").json()["codes"]) == 32
            details = {row["title"]: client.get("/api/reliability/work-orders/" + row["id"]).json()
                       for row in orders if row["title"].startswith(("AHU-12 belt replacement", "TK-03 level transmitter"))}
            yes = details["AHU-12 belt replacement close-out, photos filed"]
            assert yes["is_failure"] and {row["code"] for row in yes["codes"].values()} == {"NOISE", "WEAR", "REPLACED_PART"}
            assert details["TK-03 level transmitter calibration accepted"]["is_failure"] is False
            assert "Demo data — fictional" in client.get("/").text
            assert client.get("/api/reliability/metrics").json()["total"]["failures"] >= 4

            with app.state.SessionLocal.begin() as db:
                db.add(Setting(key="demo-test", value="keep my changes", updated_at="2026-11-30"))
            demo_mode.seed_demo(settings)
            with app.state.SessionLocal() as db:
                assert db.get(Setting, "demo-test").value == "keep my changes"
    assert not temporary.exists()

    if has_existing_data:
        assert real_data.stat().st_mtime_ns == data_mtime
        assert os.environ["TMPDIR"] == str(real_data)
        assert tempfile.tempdir is None
        assert {path: path.stat().st_mtime_ns for path in canaries} == timestamps
        assert {path: path.read_bytes() for path in canaries} == canaries
    else:
        assert not real_data.exists()


@pytest.mark.parametrize(("environment", "file_contents", "args", "reason"), [
    ({"LOGENTRA_DATABASE_URL": "postgresql://user:secret@127.0.0.1/live"}, "", [], "LOGENTRA_DATABASE_URL"),
    ({"LOGBOOK_DATABASE_URL": "sqlite:///data/logentra.db"}, "", [], "LOGBOOK_DATABASE_URL"),
    ({"LOGENTRA_DATABASE_URL": ""}, "", [], "LOGENTRA_DATABASE_URL"),
    ({"LOGENTRA_ATTACHMENTS_DIR": "data/attachments"}, "", [], "LOGENTRA_ATTACHMENTS_DIR"),
    ({}, "database_url: sqlite:///real.db", [], "database_url"),
    ({}, "attachments_dir: real-attachments", [], "attachments_dir"),
    ({"LOGENTRA_PROFILE": "production"}, "", [], "production profile"),
    ({}, "profile: production", [], "production profile"),
    ({"LOGENTRA_AUTH_MODE": "users"}, "", [], "users authentication"),
    ({"LOGBOOK_AUTH_MODE": "users"}, "", [], "users authentication"),
    ({"LOGENTRA_AUTH_MODE": "open"}, "auth_mode: users", [], "users authentication"),
    ({}, "", ["--host", "0.0.0.0"], "loopback host"),
    ({"LOGENTRA_HOST": "192.0.2.1"}, "", [], "loopback host"),
    ({"LOGENTRA_ROLE": "worker"}, "", [], "worker role"),
])
def test_refuses_before_startup(config_path, monkeypatch, capsys, environment, file_contents, args, reason):
    config_path.write_text(file_contents, encoding="utf-8")
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    def unexpected(*args, **kwargs):
        pytest.fail("Demo opened storage before checking the configuration")

    monkeypatch.setattr(tempfile, "TemporaryDirectory", unexpected)
    monkeypatch.setattr(demo_mode, "seed_demo", unexpected)
    monkeypatch.setattr(sys, "argv", ["run.py", "--demo", *args])
    from run import main

    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    stderr = capsys.readouterr().err
    assert reason in stderr and "secret" not in stderr


def test_cli_flag_help_and_subcommands(config_path):
    assert "--demo" in cli("--help").stdout
    for subcommand in ("migrate", "create-admin"):
        result = cli(subcommand, "--demo")
        assert result.returncode == 2
        assert "unrecognized arguments: --demo" in result.stderr


def test_regular_seed_sets_bootstrap_flag_only(client):
    assert client.get("/api/health").json()["demo"] is False
    assert client.post("/api/demo").status_code == 200
    assert client.get("/api/bootstrap").json()["meta"]["demo"] is True
    assert client.get("/api/health").json()["demo"] is False


def test_config_and_environment_cannot_enable_demo_mode(config_path, monkeypatch):
    config_path.write_text("demo_mode: true", encoding="utf-8")
    monkeypatch.setenv("LOGENTRA_DEMO", "1")
    assert config.load_settings().demo_mode is False
