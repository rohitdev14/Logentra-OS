"""Bootstrap helpers for the per-user desktop launcher."""
from __future__ import annotations

import json
import ntpath
import os
import socket
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile

import httpx

from logentra_server.branding import APP_VERSION, PRODUCT_NAME

HOST = "127.0.0.1"
MUTEX_NAME = r"Local\LogentraOS.Desktop"
DEMO_OVERRIDES = ("LOGENTRA_DATABASE_URL", "LOGBOOK_DATABASE_URL", "LOGENTRA_ATTACHMENTS_DIR")


def data_dir(env):
    override = env.get("LOGENTRA_DESKTOP_DATA_DIR")
    base = override or env.get("LOCALAPPDATA")
    if not base:
        raise ValueError("LOCALAPPDATA is missing. Set LOGENTRA_DESKTOP_DATA_DIR to a writable folder.")
    path_type = PureWindowsPath if PureWindowsPath(base).drive else Path
    path = path_type(base)
    if not path.is_absolute():
        raise ValueError("The Logentra data directory must be an absolute path.")
    return path if override else path / "Logentra"


def desktop_environment(directory, *, demo: bool):
    values = {
        "LOGENTRA_CONFIG": str(directory / "config.yaml"),
        "LOGENTRA_HOST": HOST,
        "LOGENTRA_OPEN_BROWSER": "0",
    }
    if demo:
        return values, DEMO_OVERRIDES
    values.update(
        LOGENTRA_DATABASE_URL="sqlite:///" + (directory / "logentra.db").as_posix(),
        LOGENTRA_ATTACHMENTS_DIR=str(directory / "attachments"),
        LOGENTRA_PROFILE="standalone",
        LOGENTRA_AUTH_MODE="open",
        LOGENTRA_AUTO_MIGRATE="on",
        LOGENTRA_ROLE="all",
        LOGENTRA_WORKERS="1",
        LOGENTRA_STORAGE="local",
    )
    return values, ("LOGENTRA_API_KEY", "LOGBOOK_API_KEY")


def is_inside(child, parent) -> bool:
    if isinstance(child, Path) and isinstance(parent, Path):
        return child.resolve().is_relative_to(parent.resolve())
    child = PureWindowsPath(ntpath.normpath(str(child)))
    parent = PureWindowsPath(ntpath.normpath(str(parent)))
    return child.is_relative_to(parent)


def guard_data_paths(directory, install_dir):
    for path in (directory, *(directory / name for name in (
        "logentra.db", "attachments", "config.yaml", "backups", "instance.json",
    ))):
        if is_inside(path, install_dir):
            raise ValueError(f"Logentra cannot use a data path inside the install directory: {path}")


def choose_port(preferred, candidates, is_free) -> int:
    for port in (preferred, *candidates):
        if is_free(port):
            return port
    raise ValueError("No free loopback port is available for Logentra.")


def port_for(env, requested, *, demo: bool, is_free) -> int:
    override = env.get("LOGENTRA_PORT") or requested
    if override is not None:
        try:
            port = int(override)
        except ValueError:
            raise ValueError("LOGENTRA_PORT must be an integer from 1 to 65535.") from None
        if not 1 <= port <= 65535:
            raise ValueError("The Logentra port must be between 1 and 65535.")
        return choose_port(port, (), is_free)
    preferred, last = (8797, 8806) if demo else (8787, 8796)
    return choose_port(preferred, range(preferred + 1, last + 1), is_free)


def port_is_free(port: int) -> bool:
    with socket.socket() as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind((HOST, port))
        except OSError:
            return False
    return True


def server_url(port: int) -> str:
    return f"http://{HOST}:{port}/"


def probe_health(port: int):
    try:
        response = httpx.get(server_url(port) + "api/health", timeout=1.0, trust_env=False)
        result = response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None
    return result if isinstance(result, dict) else None


def is_healthy(info, *, demo: bool) -> bool:
    return bool(info and info.get("ok") is True and info.get("product") == PRODUCT_NAME
                and info.get("demo") is demo)


def read_instance(path: Path):
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return info if isinstance(info, dict) else None


def write_instance(path: Path, *, pid: int, port: int, now: datetime):
    info = {"pid": pid, "port": port, "version": APP_VERSION, "started_at": now.isoformat()}
    with NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as staged:
        temporary = Path(staged.name)
        try:
            json.dump(info, staged)
            staged.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def clear_instance(path: Path):
    path.unlink(missing_ok=True)


def existing_instance(read_file, probe):
    info = read_file()
    port = info.get("port") if info else None
    if type(port) is int and 1 <= port <= 65535 and is_healthy(probe(port), demo=False):
        return server_url(port)
    return None


def migration_head() -> frozenset[str]:
    from logentra_server.database import migration_heads

    return migration_heads()


def backup_before_migration(db_path: Path, backups_dir: Path, version: str, now: datetime, *, head=None):
    if not db_path.is_file():
        return None
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as source:
        has_revision = source.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
        ).fetchone()
        current = {row[0] for row in source.execute("SELECT version_num FROM alembic_version")} if has_revision else set()
        expected = {head} if isinstance(head, str) else head if head is not None else migration_head()
        if has_revision and current == expected:
            return None

        backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = backups_dir / f"logentra-{stamp}-before-{version}.db"
        with NamedTemporaryFile(dir=backups_dir, delete=False) as staged:
            temporary = Path(staged.name)
        try:
            with closing(sqlite3.connect(temporary)) as copy:
                source.backup(copy)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)

    for old in sorted(backups_dir.glob("logentra-*-before-*.db"), reverse=True)[5:]:
        old.unlink()
    return target


def report_running(port: int, directory: Path, *, demo: bool, no_browser: bool, stopped):
    import time
    import webbrowser

    deadline = time.monotonic() + 60
    while not stopped.is_set() and time.monotonic() < deadline:
        if is_healthy(probe_health(port), demo=demo) and not stopped.is_set():
            url = server_url(port)
            print(f"Logentra is running at {url}", flush=True)
            print(f"Your data: {directory}", flush=True)
            print("To stop Logentra, press Ctrl+C or close this window.", flush=True)
            if demo:
                print("Demo data — fictional. It is deleted when you close this window.", flush=True)
            if not no_browser:
                webbrowser.open(url)
            return
        if stopped.wait(0.25):
            return
    if not stopped.is_set():
        print("Logentra did not respond on the selected port within 60 seconds.", flush=True)


def run_server(port: int, directory: Path, *, demo: bool, no_browser: bool):
    import sys
    import threading

    # Import run only after the launcher has installed the desktop environment.
    import run

    stopped = threading.Event()
    watcher = threading.Thread(
        target=report_running, args=(port, directory),
        kwargs={"demo": demo, "no_browser": no_browser, "stopped": stopped},
        daemon=True,
    )
    argv = sys.argv
    sys.argv = [argv[0], "--host", HOST, "--port", str(port), "--no-browser"]
    if demo:
        sys.argv.append("--demo")
    watcher.start()
    try:
        run.main()
    finally:
        stopped.set()
        sys.argv = argv
        watcher.join(timeout=1.5)


def run_desktop(directory: Path, install_dir: Path, *, demo: bool, no_browser: bool, port):
    import sys
    import time
    import webbrowser

    guard_data_paths(directory, install_dir)
    directory.mkdir(parents=True, exist_ok=True)
    values, removals = desktop_environment(directory, demo=demo)
    for name in removals:
        os.environ.pop(name, None)
    os.environ.update(values)

    instance = directory / "instance.json"
    with desktop_mutex(sys.platform, demo=demo) as acquire:
        deadline = time.monotonic() + 60
        while not acquire():
            url = existing_instance(lambda: read_instance(instance), probe_health)
            if url:
                print(f"Logentra is running at {url}", flush=True)
                if not no_browser:
                    webbrowser.open(url)
                return
            if time.monotonic() >= deadline:
                raise RuntimeError("Another Logentra window is open but did not become ready.")

        selected = port_for(os.environ, port, demo=demo, is_free=port_is_free)
        if demo:
            run_server(selected, directory, demo=True, no_browser=no_browser)
            return

        backup = backup_before_migration(
            directory / "logentra.db", directory / "backups", APP_VERSION, datetime.now(timezone.utc),
        )
        if backup:
            print(f"Database backup: {backup}", flush=True)
        write_instance(instance, pid=os.getpid(), port=selected, now=datetime.now(timezone.utc))
        try:
            run_server(selected, directory, demo=False, no_browser=no_browser)
        finally:
            clear_instance(instance)


@contextmanager
def desktop_mutex(platform: str, *, demo: bool):
    if platform != "win32":
        yield lambda: True
        return

    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    owned = False

    def acquire():
        nonlocal owned
        if demo:
            # Keep the installer lock visible without excluding a normal server.
            return True
        result = kernel.WaitForSingleObject(handle, 200)
        if result in (0, 0x80):  # signaled or abandoned
            owned = True
        elif result != 0x102:  # timeout
            raise ctypes.WinError(ctypes.get_last_error())
        return owned

    try:
        yield acquire
    finally:
        if owned:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


@contextmanager
def desktop_console(platform: str):
    if platform != "win32":
        yield
        return

    import ctypes
    import threading
    from _thread import interrupt_main
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.SetConsoleTitleW.argtypes = (wintypes.LPCWSTR,)
    kernel.SetConsoleTitleW(PRODUCT_NAME)

    finished = threading.Event()
    handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

    @handler_type
    def close_window(event):
        if event != 2:  # CTRL_CLOSE_EVENT; Ctrl+C uses the normal Python handler.
            return False
        interrupt_main()
        finished.wait(4)
        return True

    kernel.SetConsoleCtrlHandler.argtypes = (handler_type, wintypes.BOOL)
    registered = kernel.SetConsoleCtrlHandler(close_window, True)
    try:
        yield
    finally:
        finished.set()
        if registered:
            kernel.SetConsoleCtrlHandler(close_window, False)
