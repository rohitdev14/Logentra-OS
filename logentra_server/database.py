from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

if TYPE_CHECKING:
    from logentra_server.config import Settings

ROOT = Path(__file__).resolve().parent.parent


class Base(DeclarativeBase):
    pass


class MigrationRequired(RuntimeError):
    pass


def make_engine(
    url: str,
    *,
    pool_size: int | None = None,
    max_overflow: int | None = None,
    pool_timeout: int = 30,
):
    kwargs = {"future": True, "hide_parameters": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_pre_ping"] = True
        kwargs["pool_recycle"] = 1800
        kwargs["pool_timeout"] = pool_timeout
        if pool_size is not None:
            kwargs["pool_size"] = pool_size
        if max_overflow is not None:
            kwargs["max_overflow"] = max_overflow
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _rec):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.execute("PRAGMA temp_store=MEMORY")
            cur.execute("PRAGMA cache_size=-64000")
            cur.close()

    return engine


def make_session_factory(engine, *, timezone: str = "UTC") -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True, info={"timezone": timezone})


def alembic_config(url: str | None = None, *, settings: Settings | None = None):
    from alembic.config import Config

    from logentra_server import modules

    enabled = modules.load(settings) if settings is not None else modules.current()
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    locations = [ROOT / "migrations" / "versions"]
    locations.extend(manifest.versions_path.resolve() for manifest in enabled if manifest.versions_path is not None)
    cfg.set_main_option("path_separator", "newline")
    cfg.set_main_option("version_locations", "\n".join(str(path).replace("%", "%%") for path in locations))
    cfg.attributes["module_metadata"] = tuple(manifest.metadata for manifest in enabled if manifest.metadata is not None)
    if url:
        # alembic.ini interpolation — keep a driver URL in attributes too
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
        cfg.attributes["sqlalchemy_url"] = url
    return cfg


def migration_heads(*, settings: Settings | None = None) -> frozenset[str]:
    from alembic.script import ScriptDirectory

    scripts = ScriptDirectory.from_config(alembic_config(settings=settings))
    # Alembic omits heads already implied by another head's depends_on.
    return frozenset(scripts.get_heads(consider_depends_on=True))


def migration_revisions(engine, *, settings: Settings | None = None) -> tuple[frozenset[str], frozenset[str]]:
    from alembic.migration import MigrationContext

    heads = migration_heads(settings=settings)
    database = engine.url.database
    # SQLite would create a file on connect even when we're only inspecting it.
    if (engine.dialect.name == "sqlite" and database and database != ":memory:"
            and not engine.url.query.get("uri") and not Path(database).exists()):
        return frozenset(), heads
    with engine.connect() as conn:
        return frozenset(MigrationContext.configure(conn).get_current_heads()), heads


def require_current_revision(engine, *, settings: Settings | None = None) -> None:
    current, heads = migration_revisions(engine, settings=settings)
    if current != heads:
        raise MigrationRequired(
            f"Database revision is {', '.join(sorted(current)) or 'uninitialized'} (expected {', '.join(sorted(heads))}). "
            "Run python run.py migrate before starting Logentra OS."
        )


def run_migrations(engine, *, timezone: str | None = None, settings: Settings | None = None) -> None:
    """Apply Alembic migrations to `engine`.

    Pre-Alembic v0.3 databases (tables exist, no alembic_version) are
    stamped at 0001_initial and then upgraded to the configured heads.
    """
    from alembic import command

    url = engine.url.render_as_string(hide_password=False)
    # SQLAlchemy may render sqlite without the triple-slash form; keep the original if possible
    if not url or url.startswith("sqlite:"):
        # prefer the raw URL string we created the engine with
        url = str(engine.url)

    lock_conn = None
    if engine.dialect.name == "postgresql":
        lock_conn = engine.connect()
        lock_conn.execute(text("SELECT pg_advisory_lock(73920146)"))
        lock_conn.commit()
    try:
        insp = inspect(engine)
        tables = set(insp.get_table_names())
        if "alembic_version" not in tables and "equipment" in tables:
            cfg = alembic_config(url, settings=settings)
            with engine.begin() as conn:
                cfg.attributes["connection"] = conn
                command.stamp(cfg, "0001_initial")

        cfg = alembic_config(url, settings=settings)
        if timezone is None:
            from logentra_server.config import load_settings

            timezone = (settings or load_settings()).timezone
        cfg.attributes["install_timezone"] = timezone
        with engine.connect() as conn:
            if conn.dialect.name == "sqlite":
                # Alembic rebuilds the parent table during batch alters. Keep its children.
                conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            cfg.attributes["connection"] = conn
            try:
                command.upgrade(cfg, "heads")
                if conn.dialect.name == "sqlite" and conn.exec_driver_sql("PRAGMA foreign_key_check").first():
                    raise RuntimeError("Migration left invalid SQLite foreign keys")
                conn.commit()
            finally:
                if conn.dialect.name == "sqlite":
                    conn.rollback()
                    conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    finally:
        if lock_conn is not None:
            try:
                lock_conn.execute(text("SELECT pg_advisory_unlock(73920146)"))
                lock_conn.commit()
            finally:
                lock_conn.close()


def init_db(engine, *, timezone: str | None = None, settings: Settings | None = None) -> None:
    from logentra_server import models  # noqa: F401 — register models

    run_migrations(engine, timezone=timezone, settings=settings)
    with engine.begin() as conn:
        conn.execute(text("SELECT 1"))


def prepare_database(engine, settings: Settings) -> None:
    if settings.auto_migrate == "on":
        init_db(engine, timezone=settings.timezone, settings=settings)
    else:
        require_current_revision(engine, settings=settings)
