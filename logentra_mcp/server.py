"""Eight read-only tools for the Logentra stdio server."""

from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import Any

import anyio
from mcp.server import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations

from . import __version__, shape
from .client import LogentraClient, path_segment
from .errors import LogentraError

_READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False,
)


def build_server(client: LogentraClient) -> MCPServer:
    server = MCPServer("logentra-mcp", version=__version__, log_level="WARNING")
    labels = None
    labels_lock = anyio.Lock()

    def tool(func):
        @wraps(func)
        async def run(*args, **kwargs):
            try:
                return await func(*args, **kwargs)
            except LogentraError as exc:
                message = str(exc)
            except (KeyError, TypeError, AttributeError, ValueError):
                message = "Logentra returned an unexpected response format."
            return CallToolResult(is_error=True, content=[TextContent(type="text", text=message)])

        return server.tool(annotations=_READ_ONLY, structured_output=True)(run)

    async def get(path, params=None):
        return await anyio.to_thread.run_sync(client.get, path, params)

    async def equipment_labels():
        nonlocal labels
        async with labels_lock:
            if labels is None:
                rows = await get("/api/fields")
                labels = {row["id"]: (row.get("label"), row.get("key")) for row in rows}
        return labels

    async def list_page(path, transform, page, page_size, **filters):
        page = max(1, page)
        page_size = min(50, max(1, page_size))
        raw = await get(path, {"page": page, "page_size": page_size, **filters})
        if transform is shape.equipment:
            field_labels = await equipment_labels() if raw["items"] else {}
            items = [shape.equipment(row, field_labels) for row in raw["items"][:page_size]]
        else:
            items = [transform(row) for row in raw["items"][:page_size]]
        result = {"items": items, "total": raw["total"], "page": page, "page_size": page_size,
                  "has_more": page * page_size < raw["total"]}
        return shape.trim(result, [result])

    @tool
    async def search(query: str, per_type: int = 5) -> dict[str, Any]:
        """Search equipment, work orders, documents, and shift log entries. Use at least two characters. Returns up to 10 matches per type."""
        query = query.strip()
        if len(query) < 2:
            raise LogentraError("Use at least two characters to search.")
        per_type = min(10, max(1, per_type))
        result, pages = {}, []
        for section, path, transform in (
            ("equipment", "/api/equipment", shape.equipment_summary),
            ("work_orders", "/api/work-orders", shape.work_order),
            ("documents", "/api/documents", shape.document),
            ("shift_log_entries", "/api/shift-log-entries", shape.shift_entry),
        ):
            try:
                result[section] = await list_page(path, transform, 1, per_type, q=query)
                pages.append(result[section])
            except LogentraError as exc:
                if exc.status == 403:
                    result[section] = {"error": "not permitted"}
                else:
                    raise
        return shape.trim(result, pages)

    @tool
    async def list_equipment(q: str | None = None, area_id: str | None = None,
                             category: str | None = None, page: int = 1, page_size: int = 20) -> dict[str, Any]:
        """List equipment and its field values by label. Filter by text, area ID, or category. Up to 50 items per page."""
        return await list_page("/api/equipment", shape.equipment, page, page_size,
                               q=q, area_id=area_id, category=category)

    async def equipment_row(id_or_tag):
        encoded = path_segment(id_or_tag, reserved=("qr-labels",))
        return await get(f"/api/equipment/{encoded}")

    @tool
    async def get_equipment(id_or_tag: str) -> dict[str, Any]:
        """Get one equipment item by ID or tag, including labeled fields and measurement parameters."""
        row = await equipment_row(id_or_tag)
        result = shape.equipment(row, await equipment_labels(), detail=True)
        return shape.trim_detail(result, ("values", "params"))

    @tool
    async def get_readings(id_or_tag: str, parameter: str | None = None, since_hours: int = 24,
                           limit: int = 50, offset: int = 0) -> dict[str, Any]:
        """Get readings oldest first within the last 1 to 168 hours. Use an equipment ID or tag and an optional parameter key. Up to 100 readings per call."""
        if not 1 <= since_hours <= 168:
            raise LogentraError("since_hours must be between 1 and 168.")
        if offset < 0:
            raise LogentraError("offset must be at least zero.")
        limit = min(100, max(1, limit))
        since = datetime.now(timezone.utc) - timedelta(hours=since_hours)
        params = {"parameter": parameter, "from": since.isoformat(timespec="seconds"),
                  "limit": limit, "offset": offset}
        resolved = True
        try:
            row = await equipment_row(id_or_tag)
            params["equipment_id"] = row["id"]
        except LogentraError as exc:
            if exc.status != 403:
                raise
            # A custom role can allow readings without allowing equipment lookups.
            resolved = False
            params["equipment_id"] = id_or_tag
        raw = await get("/api/readings", params)
        if not raw["readings"] and not resolved:
            tag_params = {**params, "equipment_id": None, "tag": id_or_tag}
            raw = await get("/api/readings", tag_params)
            params = tag_params
        items = [shape.fields(row, shape.READING_FIELDS) for row in raw["readings"][:limit]]
        has_more = False
        if len(items) == limit:
            next_page = await get("/api/readings", {**params, "limit": 1, "offset": offset + limit})
            has_more = bool(next_page["readings"])
        result = {"items": items, "offset": offset, "limit": limit, "has_more": has_more,
                  "next_offset": offset + len(items)}
        shape.trim(result, [result])
        result["next_offset"] = offset + len(items) if result["has_more"] else None
        return result

    @tool
    async def list_shift_log_entries(from_date: str | None = None, to_date: str | None = None,
                                     area_id: str | None = None, severity: str | None = None,
                                     equipment_id: str | None = None, q: str | None = None,
                                     page: int = 1, page_size: int = 20) -> dict[str, Any]:
        """List shift log entries and attachment names. Dates use YYYY-MM-DD. Up to 50 entries per page."""
        return await list_page("/api/shift-log-entries", shape.shift_entry, page, page_size,
                               **{"from": from_date, "to": to_date, "area": area_id, "equipment": equipment_id},
                               severity=severity, q=q)

    @tool
    async def list_work_orders(status: str = "open", priority: str | None = None,
                               equipment_id: str | None = None, q: str | None = None,
                               page: int = 1, page_size: int = 20) -> dict[str, Any]:
        """List work orders. Use open, in_progress, on_hold, done, closed, or any for all statuses. Up to 50 orders per page."""
        return await list_page("/api/work-orders", shape.work_order, page, page_size,
                               status=None if status == "any" else status, priority=priority,
                               equipment_id=equipment_id, q=q)

    @tool
    async def get_work_order(id: str) -> dict[str, Any]:
        """Get one work order by ID, with its description and up to 20 newest comments."""
        row = await get(f"/api/work-orders/{path_segment(id)}")
        return shape.trim_detail(shape.work_order(row, detail=True), ("comments",))

    @tool
    async def list_documents(status: str | None = None, equipment_id: str | None = None,
                             work_order_id: str | None = None, document_type: str | None = None,
                             q: str | None = None, page: int = 1, page_size: int = 20) -> dict[str, Any]:
        """List document and current-version metadata. Returns up to 50 documents per page."""
        return await list_page("/api/documents", shape.document, page, page_size,
                               status=status, equipment_id=equipment_id, work_order_id=work_order_id,
                               document_type=document_type, q=q)

    return server
