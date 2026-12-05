"""Read-only Modbus TCP connector for Logentra."""
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("logentra-os")
except PackageNotFoundError:
    __version__ = "0.8.6"

INGEST_PERMISSIONS = frozenset({"readings.write"})
