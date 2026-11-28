import ast
import asyncio
import json
from pathlib import Path

import httpx
import pytest
from mcp import Client

from logentra_mcp import shape
from logentra_mcp.client import MAX_BODY, LogentraClient
from logentra_mcp.config import Config
from logentra_mcp.server import build_server

TOKEN = "lbk_fixture_only"
TOOL_NAMES = {
    "search", "list_equipment", "get_equipment", "get_readings", "list_shift_log_entries",
    "list_work_orders", "get_work_order", "list_documents",
}
SNAPSHOT = Path(__file__).parent / "snapshots" / "mcp_tools.json"


def build(transport):
    config = Config("https://logbook.northbrook.example", TOKEN)
    http = httpx.Client(base_url=config.url, transport=httpx.MockTransport(transport))
    return build_server(LogentraClient(config, http))


async def describe_tools():
    async with Client(build_server(None)) as client:
        tools = (await client.list_tools()).tools
    return sorted(
        [tool.model_dump(by_alias=True, exclude_none=True, include={"name", "description", "input_schema", "annotations"})
         for tool in tools],
        key=lambda tool: tool["name"],
    )


@pytest.mark.asyncio
async def test_schema_snapshot():
    tools = await describe_tools()
    assert {tool["name"] for tool in tools} == TOOL_NAMES
    for tool in tools:
        assert tool["name"].startswith(("search", "list_", "get_"))
        assert tool["annotations"] == {
            "readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False,
        }
    expected = json.dumps(tools, indent=2, sort_keys=True) + "\n"
    assert SNAPSHOT.read_text() == expected, (
        "MCP schema changed. Review the contract, then run PYTHONPATH=. python tests/test_mcp_tools.py to refresh the snapshot."
    )
    assert TOKEN not in expected


def test_http_and_import_isolation():
    assert {name for name in vars(LogentraClient) if not name.startswith("_")} == {"get"}
    write_methods = {"post", "put", "patch", "delete", "request"}
    root = Path(__file__).resolve().parents[1]
    for package, blocked in (("logentra_mcp", {"logentra_server", "sqlalchemy"}),
                             ("logentra_server", {"logentra_mcp"})):
        for path in (root / package).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Import):
                    assert all(alias.name.split(".")[0] not in blocked for alias in node.names), path
                if isinstance(node, ast.ImportFrom) and node.module:
                    assert node.module.split(".")[0] not in blocked, path
                if package == "logentra_mcp" and isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    assert node.func.attr not in write_methods, path
                    if node.func.attr == "stream":
                        assert isinstance(node.args[0], ast.Constant) and node.args[0].value == "GET"


@pytest.mark.asyncio
async def test_all_tools_forward_get_filters_and_shape_results():
    calls = []
    equipment = {"id": "eq_p101", "tag": "P-101", "values": {"fld_cat": "Pump"},
                 "params": [{"key": "flow", "min": 0, "unit": "m³/h", "private": "hidden"}]}
    order = {"id": "wo_1", "title": "Inspect P-101", "assignee_id": "user_1",
             "comments": [{"author": "Operator", "body": str(index), "created_at": f"{index:02}", "user_id": "hidden"}
                          for index in range(25)]}
    shift = {"id": "entry_1", "body": "a" * 500, "author_id": "hidden",
             "attachments": [{"filename": "/private/inspection.txt", "storage_path": "hidden"}],
             "comments": [{"body": "hidden"}]}
    document = {"id": "doc_1", "title": TOKEN, "current_version": {
        "version_no": 1, "filename": "test-sheet.pdf", "storage_path": "/private/file", "size": 50,
    }}
    page_rows = {
        "/api/equipment": equipment, "/api/work-orders": order,
        "/api/shift-log-entries": shift, "/api/documents": document,
    }

    def transport(request):
        calls.append((request.url.path, dict(request.url.params)))
        assert request.method == "GET"
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        assert request.headers["accept"] == "application/json"
        assert request.headers["user-agent"].startswith("logentra-mcp/")
        path = request.url.path
        if path in page_rows:
            return httpx.Response(200, json={"items": [page_rows[path]], "total": 151})
        if path == "/api/fields":
            return httpx.Response(200, json=[{"id": "fld_cat", "key": "category", "label": "Category"}])
        if path == "/api/equipment/P-101":
            return httpx.Response(200, json=equipment)
        if path == "/api/work-orders/wo_1":
            return httpx.Response(200, json=order)
        assert path == "/api/readings"
        rows = [{"ts": "2026-01-01", "value": 0, "out_of_range": False, "remarks": "hidden"}] * int(request.url.params["limit"])
        return httpx.Response(200, json={"readings": rows})

    async with Client(build(transport)) as client:
        async def call(name, **kwargs):
            result = await client.call_tool(name, kwargs)
            assert not result.is_error, result
            assert TOKEN not in str(result)
            return result.structured_content

        results = await call("search", query="P-101", per_type=100)
        assert set(results) == {"equipment", "work_orders", "documents", "shift_log_entries"}
        assert all(result["page_size"] == 10 for result in results.values())
        assert [path for path, _ in calls] == [
            "/api/equipment", "/api/work-orders", "/api/documents", "/api/shift-log-entries",
        ]
        listing = await call("list_equipment", q="pump", area_id="area", category="Pump", page=2, page_size=500)
        assert listing == {"items": [{"id": "eq_p101", "tag": "P-101", "category": "Pump",
                                      "values": {"Category": "Pump"}}],
                           "total": 151, "page": 2, "page_size": 50, "has_more": True}
        assert (await call("get_equipment", id_or_tag="P-101"))["params"] == [{"key": "flow", "min": 0, "unit": "m³/h"}]
        readings = await call("get_readings", id_or_tag="P-101", parameter="flow", since_hours=30, limit=10000, offset=10)
        assert readings["next_offset"] == 110 and readings["has_more"]
        assert readings["items"][0] == {"ts": "2026-01-01", "value": 0, "out_of_range": False}
        logs = await call("list_shift_log_entries", from_date="2026-01-01", to_date="2026-01-02",
                          area_id="area", severity="low", equipment_id="eq_p101", q="pump")
        assert logs["items"] == [{"id": "entry_1", "body": "a" * 399 + "…",
                                  "comment_count": 1, "attachment_names": ["inspection.txt"]}]
        work = await call("list_work_orders", status="any", priority="high", equipment_id="eq_p101", q="pump")
        assert work["items"] == [{"id": "wo_1", "title": "Inspect P-101"}]
        detail = await call("get_work_order", id="wo_1")
        assert len(detail["comments"]) == 20
        assert detail["comments"][0] == {"author": "Operator", "body": "24", "created_at": "24"}
        docs = await call("list_documents", status="draft", equipment_id="eq_p101", work_order_id="wo_1",
                          document_type="inspection", q="pump")
        assert docs["items"] == [{"id": "doc_1", "title": "[redacted]",
                                  "current_version": {"version_no": 1, "filename": "test-sheet.pdf", "size": 50}}]

    assert calls.count(("/api/fields", {})) == 1
    for path in page_rows:
        assert (path, {"page": "1", "page_size": "10", "q": "P-101"}) in calls
    assert ("/api/equipment", {"page": "2", "page_size": "50", "q": "pump",
                               "area_id": "area", "category": "Pump"}) in calls
    assert ("/api/shift-log-entries", {"page": "1", "page_size": "20", "from": "2026-01-01",
                                     "to": "2026-01-02", "area": "area", "equipment": "eq_p101",
                                     "severity": "low", "q": "pump"}) in calls
    assert ("/api/work-orders", {"page": "1", "page_size": "20", "priority": "high",
                                "equipment_id": "eq_p101", "q": "pump"}) in calls
    assert ("/api/documents", {"page": "1", "page_size": "20", "status": "draft",
                              "equipment_id": "eq_p101", "work_order_id": "wo_1",
                              "document_type": "inspection", "q": "pump"}) in calls
    reading_calls = [params for path, params in calls if path == "/api/readings"]
    window = reading_calls[0]["from"]
    assert reading_calls == [
        {"equipment_id": "eq_p101", "parameter": "flow", "from": window, "limit": "100", "offset": "10"},
        {"equipment_id": "eq_p101", "parameter": "flow", "from": window, "limit": "1", "offset": "110"},
    ]


@pytest.mark.parametrize("id_value", ["../users", "a/b", "", "a" * 200, ".", "..", "?", "#", "\\", "\n", "%2E%2E", "%252Fusers"])
@pytest.mark.asyncio
async def test_invalid_ids_make_no_request(id_value):
    def transport(request):
        pytest.fail(f"Expected no request to {request.url}")

    async with Client(build(transport)) as client:
        for name, key in (("get_equipment", "id_or_tag"), ("get_readings", "id_or_tag"), ("get_work_order", "id")):
            result = await client.call_tool(name, {key: id_value})
            assert result.is_error
            assert "valid equipment tag or ID" in result.content[0].text


@pytest.mark.asyncio
async def test_cap_applies_to_total_search_and_list_output():
    row = {"id": "id", "title": "🔧" * 500, "body": "🔧" * 500}

    def transport(request):
        if request.url.path == "/api/fields":
            return httpx.Response(200, json=[])
        count = int(request.url.params["page_size"])
        return httpx.Response(200, json={"total": count, "items": [row] * count})

    async with Client(build(transport)) as client:
        listed = (await client.call_tool("list_shift_log_entries", {"page_size": 50})).structured_content
        result = (await client.call_tool("search", {"query": "pump", "per_type": 10})).structured_content
    assert 0 < len(listed["items"]) < listed["total"]
    assert listed["has_more"] and shape.size(listed) <= shape.MAX_RESULT
    assert shape.size(result) <= shape.MAX_RESULT
    assert any(section["has_more"] for section in result.values())


@pytest.mark.parametrize(("failure", "message"), [
    (401, "Logentra rejected the token (401): Invalid [redacted]. It may be revoked or expired; create a new read-only key."),
    (403, "The token's role is not allowed to read this (403): Invalid [redacted]."),
    (404, "Logentra could not find the requested item (404)."),
    (422, "Logentra rejected the request (422): Invalid [redacted]."),
    (500, "Logentra could not complete the request."),
    (302, "Logentra returned an unexpected redirect."),
    ("html", "Logentra returned an invalid JSON response."),
    ("oversized", "Logentra's response exceeds 2 MiB."),
    ("encoded", "Logentra returned an unexpected content encoding."),
    (httpx.ReadTimeout, "The request to Logentra timed out."),
    (httpx.ConnectError, "Could not connect to Logentra."),
])
@pytest.mark.asyncio
async def test_safe_tool_errors(failure, message, caplog, capsys):
    def transport(request):
        if isinstance(failure, int):
            return httpx.Response(failure, json={"detail": f"Invalid {TOKEN}"})
        if failure == "html":
            return httpx.Response(200, text=f"<html>{TOKEN}</html>")
        if failure == "encoded":
            return httpx.Response(200, headers={"Content-Type": "application/json", "Content-Encoding": "gzip"})
        if failure == "oversized":
            return httpx.Response(200, content=b"x" * (MAX_BODY + 1),
                                  headers={"Content-Type": "application/json"})
        raise failure(TOKEN, request=request)

    async with Client(build(transport)) as client:
        result = await client.call_tool("list_work_orders", {})
        assert result.is_error
        assert result.content[0].text == message
    assert TOKEN not in caplog.text + str(capsys.readouterr()) + str(result)
    assert "Traceback" not in caplog.text


@pytest.mark.asyncio
async def test_search_partial_denial_and_invalid_token():
    unauthorized = False

    def transport(request):
        if request.url.path == "/api/equipment":
            return httpx.Response(403)
        if request.url.path == "/api/documents" and unauthorized:
            return httpx.Response(401, json={"detail": "API key expired"})
        return httpx.Response(200, json={"items": [], "total": 0})

    async with Client(build(transport)) as client:
        result = await client.call_tool("search", {"query": "pump"})
        assert result.structured_content["equipment"] == {"error": "not permitted"}
        assert "items" in result.structured_content["work_orders"]
        unauthorized = True
        result = await client.call_tool("search", {"query": "pump"})
        assert result.is_error and "API key expired" in result.content[0].text
        result = await client.call_tool("search", {"query": " "})
        assert result.is_error and "at least two characters" in result.content[0].text


@pytest.mark.asyncio
async def test_readings_only_role_can_query_by_tag():
    calls = []

    def transport(request):
        if request.url.path.startswith("/api/equipment/"):
            return httpx.Response(403, json={"detail": "Permission denied"})
        assert request.url.path == "/api/readings"
        filters = dict(request.url.params)
        calls.append(filters)
        rows = [{"value": 50}] if filters.get("tag") == "P-101" and filters["offset"] == "0" else []
        return httpx.Response(200, json={"readings": rows})

    async with Client(build(transport)) as client:
        result = await client.call_tool("get_readings", {"id_or_tag": "P-101", "limit": 1})
        assert not result.is_error, result
        assert result.structured_content == {
            "items": [{"value": 50}], "offset": 0, "limit": 1, "has_more": False, "next_offset": None,
        }
    assert calls[0]["equipment_id"] == "P-101" and "tag" not in calls[0]
    assert calls[1]["tag"] == "P-101" and "equipment_id" not in calls[1]
    assert calls[2]["tag"] == "P-101" and calls[2]["offset"] == "1"


if __name__ == "__main__":
    SNAPSHOT.parent.mkdir(exist_ok=True)
    SNAPSHOT.write_text(json.dumps(asyncio.run(describe_tools()), indent=2, sort_keys=True) + "\n")
