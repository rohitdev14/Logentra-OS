"""Command line entry point for the local stdio bridge."""

import argparse
import sys

from . import READ_PERMISSIONS
from .client import LogentraClient
from .config import Config
from .errors import LogentraError


def check_token(client: LogentraClient, config: Config) -> dict:
    identity = client.get("/api/auth/me")
    permissions = identity.get("permissions") if isinstance(identity, dict) else None
    if not isinstance(permissions, list) or not all(isinstance(item, str) for item in permissions):
        raise LogentraError("Logentra did not report the token's permissions.")
    extra = set(permissions) - READ_PERMISSIONS
    if identity.get("mode") in {"open", "legacy_key"} or extra:
        names = ", ".join(sorted(extra)) or identity["mode"]
        names = " ".join(names.split())[:400]
        message = f"This token can do more than read (extra: {names}). Create a read-only key (role viewer) and use that."
        if not config.allow_broad_token:
            raise LogentraError(message)
        sys.stderr.write(f"WARNING: Broad token explicitly allowed. {message}\n")
    return identity


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the read-only Logentra MCP bridge over stdio.")
    parser.add_argument("--check", action="store_true", help="Check the connection and token, then exit.")
    args = parser.parse_args(argv)
    try:
        from .server import build_server
    except ImportError:
        sys.stderr.write('Install MCP support with pip install "logentra-os[mcp]".\n')
        return 2

    try:
        config = Config.from_env()
        if config.uses_cleartext:
            sys.stderr.write("WARNING: LOGENTRA_URL uses HTTP to a non-loopback host. The token travels in clear text.\n")
        with LogentraClient(config) as client:
            identity = check_token(client, config)
            if args.check:
                health = client.get("/api/health")
                version = health.get("version") if isinstance(health, dict) else None
                scope = ", ".join(f"{name}={identity[name]}" for name in ("site_id", "area_id") if identity.get(name))
                summary = (f"Logentra {version or 'unknown'} | user {identity.get('username') or 'unknown'}"
                           f" | role {identity.get('role') or 'unknown'} | scope {scope or 'global'}"
                           f" | permissions {len(identity['permissions'])}")
                sys.stdout.write(" ".join(summary.split()) + "\n")
            else:
                build_server(client).run(transport="stdio")
    except LogentraError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
