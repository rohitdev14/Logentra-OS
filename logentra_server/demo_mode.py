"""Isolate and seed the CLI's disposable Northbrook Works instance."""
from __future__ import annotations

import os
import signal
import tempfile
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from logentra_server import config, demo
from logentra_server.config import (
    DEFAULT_ATTACHMENTS_DIR, DEFAULT_DATABASE_URL, Settings, apply_env_overrides, read_config,
)
from logentra_server.database import make_engine, make_session_factory, prepare_database
from logentra_server.models import Setting
from logentra_server.storage import LocalStorage


class DemoModeError(ValueError):
    """Configuration is incompatible with a disposable demo."""


def demo_preferences(host: str | None, port: int | None) -> Settings:
    """Check both configuration sources before resolving any database paths."""
    for name in ("LOGENTRA_DATABASE_URL", "LOGBOOK_DATABASE_URL", "LOGENTRA_ATTACHMENTS_DIR"):
        if name in os.environ:
            raise DemoModeError(f"unset {name} before starting the demo")

    config = read_config()
    if config.get("database_url", DEFAULT_DATABASE_URL) != DEFAULT_DATABASE_URL:
        raise DemoModeError("the config file specifies a database_url")
    attachments = config.get("attachments_dir", DEFAULT_ATTACHMENTS_DIR.as_posix())
    if not isinstance(attachments, str) or Path(attachments) != DEFAULT_ATTACHMENTS_DIR:
        raise DemoModeError("the config file specifies an attachments_dir")

    effective = apply_env_overrides(config)
    if "production" in (config.get("profile"), effective.get("profile")):
        raise DemoModeError("the production profile cannot run a demo")
    auth_modes = [config.get("auth_mode", ""), effective.get("auth_mode", "")]
    auth_modes.extend(os.getenv(name, "") for name in ("LOGENTRA_AUTH_MODE", "LOGBOOK_AUTH_MODE"))
    if any(str(mode).strip().lower() in {"users", "user", "on", "1", "true"} for mode in auth_modes):
        raise DemoModeError("users authentication is configured")
    if effective.get("role") == "worker":
        raise DemoModeError("the worker role has no HTTP server")

    if host is not None:
        effective["host"] = host
    if port is not None:
        effective["port"] = port
    if effective.get("host", "127.0.0.1") not in {"127.0.0.1", "::1", "localhost"}:
        raise DemoModeError("the demo requires a loopback host (127.0.0.1, ::1, or localhost)")
    return Settings.model_validate(effective)


def isolated_settings(preferences: Settings, directory: Path) -> Settings:
    directory = directory.resolve()
    # Retain local preferences and use clean defaults for access and integrations.
    return Settings(
        host=preferences.host, port=preferences.port, timezone=preferences.timezone,
        open_browser=preferences.open_browser, role=preferences.role,
        database_url=f"sqlite:///{(directory / 'logentra.db').as_posix()}",
        attachments_dir=directory / "attachments",
        auto_migrate="on", workers=1, demo_mode=True,
    )


def seed_demo(settings: Settings) -> None:
    """Prepare the isolated database and seed it once before serving HTTP."""
    if not settings.demo_mode:
        raise DemoModeError("demo seeding requires isolated settings")
    engine = make_engine(settings.sqlalchemy_url)
    try:
        prepare_database(engine, settings)
        session_factory = make_session_factory(engine, timezone=settings.timezone)
        with session_factory() as db:
            flag = db.get(Setting, "demo")
            if flag is not None and flag.value == "1":
                return
            storage = LocalStorage(settings.attachments_dir)
            storage.initialize()
            demo.load_demo(db, storage=storage, actor="demo", demo_mode=True)
    finally:
        engine.dispose()


def _temporary_parent() -> Path:
    live_data = (config.ROOT / "data").resolve()
    overrides = {name: os.environ[name] for name in ("TMPDIR", "TEMP", "TMP") if name in os.environ}
    cached = tempfile.tempdir

    # gettempdir() probes candidate directories by writing a file. Check the
    # overrides first so that even this probe stays out of live data.
    unsafe_override = any(
        value and Path(value).resolve().is_relative_to(live_data)
        for value in overrides.values()
    )
    unsafe_cache = cached is not None and Path(os.fsdecode(cached)).resolve().is_relative_to(live_data)
    if unsafe_override or unsafe_cache:
        try:
            for name in overrides:
                del os.environ[name]
            tempfile.tempdir = None
            parent = Path(tempfile.gettempdir()).resolve()
        finally:
            os.environ.update(overrides)
            tempfile.tempdir = cached
    else:
        parent = Path(tempfile.gettempdir()).resolve()

    if parent.is_relative_to(live_data) or not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
        raise DemoModeError("no writable temporary directory outside the app's data directory")
    return parent


@contextmanager
def demo_session(preferences: Settings):
    # Uvicorn re-raises SIGTERM after graceful shutdown. Unwind the temp
    # directory context instead of taking Python's default immediate exit.
    def terminate(_signum, _frame):
        raise SystemExit(0)

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        with tempfile.TemporaryDirectory(prefix="logentra-demo-", dir=_temporary_parent()) as temporary:
            settings = isolated_settings(preferences, Path(temporary))
            seed_demo(settings)
            yield settings
    finally:
        signal.signal(signal.SIGTERM, previous)


def serve_demo(settings: Settings, *, reload: bool, **options) -> None:
    import uvicorn

    from logentra_server.app import create_app

    if not reload:
        uvicorn.run(create_app(settings), log_level="info", **options)
        return

    from uvicorn.supervisors import ChangeReload

    # Pass the isolated settings to spawned reload workers by value. The parent
    # owns the temporary directory and seed; children only open that database.
    # Uvicorn configures file watching when initialized with an import string.
    config = uvicorn.Config("logentra_server.app:create_app", factory=True, reload=True, **options)
    config.app = partial(create_app, settings)
    server = uvicorn.Server(config)
    with config.bind_socket() as listener:
        ChangeReload(config, target=server.run, sockets=[listener]).run()
