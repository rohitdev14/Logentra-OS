"""Console entry point for the Windows one-folder distribution."""
from __future__ import annotations

import argparse
import multiprocessing
import os
import sys
from pathlib import Path

from logentra_server.desktop import data_dir, desktop_console, run_desktop


def main() -> int:
    # Alembic loads bundled migration sources via the standard Python loader.
    if getattr(sys, "frozen", False):
        sys.dont_write_bytecode = True
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    if not sys.stderr.isatty():
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Logentra OS desktop")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int)
    args = parser.parse_args()

    directory = "unavailable"
    try:
        directory = Path(data_dir(os.environ)).resolve()
        install_dir = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
        with desktop_console(sys.platform):
            run_desktop(directory, install_dir, demo=args.demo, no_browser=args.no_browser, port=args.port)
        return 0
    except KeyboardInterrupt:
        return 0
    except SystemExit as exc:
        if exc.code in (0, None):
            return 0
        message = str(exc) if isinstance(exc.code, str) else "The server could not start. See the message above."
    except Exception as exc:
        message = str(exc) or "The server could not start."

    print(f"Logentra could not start: {message}\nYour data: {directory}", file=sys.stderr, flush=True)
    try:
        input("Press Enter to close this window.")
    except (EOFError, KeyboardInterrupt):
        pass
    return 1


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
