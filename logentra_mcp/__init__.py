"""Read-only MCP bridge for a Logentra instance."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("logentra-os")
except PackageNotFoundError:
    __version__ = "0.8.4"

READ_PERMISSIONS = frozenset({
    "equipment.read", "records.read", "templates.read", "readings.read",
    "workorders.read", "documents.read", "shiftlog.read",
})
