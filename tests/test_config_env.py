"""LOGENTRA_* env vars take precedence; deprecated LOGBOOK_* names still work."""
from __future__ import annotations

from logentra_server.config import env_value, load_settings


def test_logentra_overrides_logbook(monkeypatch, tmp_path):
    monkeypatch.setenv("LOGBOOK_PORT", "9001")
    monkeypatch.setenv("LOGENTRA_PORT", "9002")
    monkeypatch.setenv("LOGENTRA_CONFIG", str(tmp_path / "missing.yaml"))
    settings = load_settings(tmp_path / "missing.yaml")
    assert settings.port == 9002


def test_logbook_fallback(monkeypatch, tmp_path):
    monkeypatch.delenv("LOGENTRA_AUTH_MODE", raising=False)
    monkeypatch.setenv("LOGBOOK_AUTH_MODE", "users")
    settings = load_settings(tmp_path / "missing.yaml")
    assert settings.auth_mode == "users"


def test_env_value_prefers_first(monkeypatch):
    monkeypatch.setenv("LOGENTRA_API_KEY", "new")
    monkeypatch.setenv("LOGBOOK_API_KEY", "old")
    assert env_value("LOGENTRA_API_KEY", "LOGBOOK_API_KEY") == "new"
    monkeypatch.delenv("LOGENTRA_API_KEY")
    assert env_value("LOGENTRA_API_KEY", "LOGBOOK_API_KEY") == "old"


def test_login_throttle_settings_from_environment(monkeypatch):
    from logentra_server.config import load_settings
    monkeypatch.setenv("LOGENTRA_TRUSTED_PROXIES", "172.16.0.0/12,10.0.0.5")
    monkeypatch.setenv("LOGENTRA_LOGIN_ATTEMPTS_PER_MINUTE", "7")
    settings = load_settings(None)
    assert settings.trusted_proxies == ["172.16.0.0/12", "10.0.0.5"]
    assert settings.login_attempts_per_minute == 7


def test_default_worker_count(monkeypatch):
    import run
    from logentra_server.config import Settings
    pg = "postgresql+psycopg://u:p@db/x"
    monkeypatch.setattr(run.os, "sched_getaffinity", lambda _pid: set(range(8)), raising=False)
    assert run.default_workers(Settings(profile="production", database_url=pg)) == 3
    monkeypatch.setattr(run.os, "sched_getaffinity", lambda _pid: {0}, raising=False)
    assert run.default_workers(Settings(profile="production", database_url=pg)) == 2
    assert run.default_workers(Settings(database_url="sqlite:///x.db")) == 1


def test_notification_network_settings(monkeypatch, tmp_path, portable_ca_bundle):
    import pytest
    from pydantic import ValidationError
    from logentra_server.config import Settings

    ca = portable_ca_bundle
    monkeypatch.setenv("LOGENTRA_NOTIFY_ALLOWED_HOSTS", "Relay.Northbrook.Example,relay.northbrook.example")
    monkeypatch.setenv("LOGENTRA_NOTIFY_CA_BUNDLE", ca)
    settings = load_settings(tmp_path / "missing.yaml")
    assert settings.notify_allowed_hosts == ["relay.northbrook.example"]
    assert settings.notify_ca_bundle == ca

    for host in ("https://relay.northbrook.example", "relay.northbrook.example:8443",
                 "*.northbrook.example", "relay.northbrook.example/path", "relay.northbrook.example."):
        with pytest.raises(ValidationError, match="Invalid notification allowed host"):
            Settings(notify_allowed_hosts=[host])

    missing = str(tmp_path / "private-file.pem")
    with pytest.raises(ValidationError, match="Cannot load notification CA bundle") as error:
        Settings(notify_ca_bundle=missing)
    assert missing not in str(error.value)

    production = {"profile": "production", "database_url": "postgresql+psycopg://u:p@db/x", "auth_mode": "users"}
    assert Settings(**production, notify_allowed_hosts=settings.notify_allowed_hosts).notify_allowed_hosts
    with pytest.raises(ValidationError):
        Settings(**production, webhook_private_destinations=True)
