"""Command-line entry point for the Modbus edge connector."""
import argparse
import asyncio
import json
import logging
import os
import signal
import sqlite3
import sys
import time

import httpx

from .config import load_config, load_connection
from .errors import EdgeError, install_redaction, redact

log = logging.getLogger(__name__)
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        super().error(redact(message, os.environ.get("LOGENTRA_TOKEN", "")))


async def check(config, token):
    from .poller import check_device

    results = await asyncio.gather(*(check_device(device) for device in config.devices))
    print("device | point | tag.parameter | raw | value | status")
    ok = True
    for device, rows in zip(config.devices, results, strict=True):
        for point, raw, value, status in rows:
            line = f"{device.id} | {point.id} | {point.target}.{point.parameter} | {raw} | {value} | {status}"
            print(redact(line, token))
            ok &= status == "ok"
    return 0 if ok else 2


async def push_loop(config, sender, stop):
    from .poller import wait

    due = time.monotonic() + config.flush_interval_s
    while not stop.is_set():
        if sender.ready() or time.monotonic() >= due:
            flushing = asyncio.create_task(asyncio.to_thread(sender.flush))
            try:
                await asyncio.shield(flushing)
            except asyncio.CancelledError:
                await flushing
                raise
            due = time.monotonic() + config.flush_interval_s
        await wait(stop, min(0.1, max(0, due - time.monotonic())))


async def run(config, outbox, sender):
    from .poller import poll_device

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    installed = []
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stop.set)
            installed.append(signum)
        except NotImplementedError:
            break
    try:
        try:
            async with asyncio.TaskGroup() as tasks:
                for device in config.devices:
                    tasks.create_task(poll_device(config, device, outbox, sender, stop))
                tasks.create_task(push_loop(config, sender, stop))
                await stop.wait()
        except* asyncio.CancelledError:
            pass
        except* (OSError, sqlite3.Error):
            raise EdgeError("Could not use the edge buffer") from None
        await asyncio.to_thread(sender.flush, final_timeout=10)
    finally:
        for signum in installed:
            loop.remove_signal_handler(signum)


def main(argv=None):
    parser = SafeArgumentParser(prog="logentra-edge")
    parser.add_argument("--log-level", choices=LEVELS, default="INFO")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("validate", "check", "run", "status"):
        sub = commands.add_parser(command)
        sub.add_argument("--config", required=True)
        sub.add_argument("--log-level", choices=LEVELS, default=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    logging.basicConfig(level=args.log_level, format="%(levelname)s %(message)s")
    token = os.environ.get("LOGENTRA_TOKEN", "")
    previous = install_redaction(token)
    try:
        try:
            import pymodbus  # noqa: F401
        except ImportError:
            raise EdgeError('Install Modbus support with pip install "logentra-os[modbus]"') from None
        from .outbox import Outbox
        from .sender import Sender

        config = load_config(args.config)
        if args.command == "validate":
            print("Point map is valid.")
            return 0
        if args.command == "status":
            if not config.buffer_path.exists():
                raise EdgeError("The edge buffer does not exist yet")
            outbox = Outbox(config, readonly=True)
            try:
                print(redact(json.dumps(outbox.status()), token))
            finally:
                outbox.close()
            return 0
        connection = load_connection()
        sender = Sender(connection, config)
        try:
            sender.startup()
            if args.command == "check":
                return asyncio.run(check(config, connection.token))
            outbox = Outbox(config)
            try:
                sender.attach_outbox(outbox)
                asyncio.run(run(config, outbox, sender))
            finally:
                outbox.close()
        finally:
            sender.close()
        return 0
    except KeyboardInterrupt:
        return 0
    except EdgeError as error:
        print(redact(str(error), token), file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error, httpx.InvalidURL):
        print("Could not initialize the edge connection or use its SQLite buffer.", file=sys.stderr)
        return 2
    finally:
        logging.setLogRecordFactory(previous)


if __name__ == "__main__":
    sys.exit(main())
