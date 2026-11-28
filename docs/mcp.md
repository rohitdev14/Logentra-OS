# Read-only MCP bridge

`logentra-mcp` runs locally alongside your AI app. The app calls it over stdio to look up equipment, readings, shift log entries, work orders, and document metadata through your Logentra instance's HTTP API.

The bridge uses a `viewer` API key bound to a Logentra user. A key is limited to the permissions shared by its role and the user's role, and it inherits the user's site and area scope. All eight tools use GET. The bridge checks the key's effective permissions on startup and normally refuses any token with permissions beyond the built-in viewer role. Every key expires. An administrator can see the key's last use in the API key list as `last_used_at` and revoke the key when needed.

Anything a tool returns is sent to the AI app and its model provider, so use a scoped viewer account.

## Install and create a key

From a checkout, install the optional MCP extra in the Python environment your AI app will use.

```sh
pip install ".[mcp]"
```

Run Logentra with `LOGENTRA_AUTH_MODE=users`. Sign in as an administrator, open **Users**, and click **Read-only key** for the account whose site and area scope the bridge should use. Copy the key when the dialog shows it.

The existing key API also accepts `role: viewer`. Set `LOGENTRA_ADMIN_TOKEN` to an administrator's login token and `LOGENTRA_USER_ID` to the target account's ID before running this example. The response shows the new key once.

```sh
curl --fail-with-body https://logbook.northbrook.example/api/users/"$LOGENTRA_USER_ID"/api-keys \
  -X POST \
  -H "Authorization: Bearer $LOGENTRA_ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name":"MCP read-only key","role":"viewer"}'
```

Set `LOGENTRA_URL` and `LOGENTRA_TOKEN` in the environment and run `logentra-mcp --check` to see the server version, username, role, scope, and permission count.

## Claude Desktop

Add the bridge to `claude_desktop_config.json`. Use the executable's absolute path if Claude Desktop cannot find it.

```json
{
  "mcpServers": {
    "logentra": {
      "command": "logentra-mcp",
      "env": {
        "LOGENTRA_URL": "https://logbook.northbrook.example",
        "LOGENTRA_TOKEN": "<read-only-key>"
      }
    }
  }
}
```

## Cursor

Add the bridge to `.cursor/mcp.json` for the project, or to `~/.cursor/mcp.json` for your local account.

```json
{
  "mcpServers": {
    "logentra": {
      "command": "logentra-mcp",
      "env": {
        "LOGENTRA_URL": "https://logbook.northbrook.example",
        "LOGENTRA_TOKEN": "<read-only-key>"
      }
    }
  }
}
```

## Tools

| Tool | What it returns | Limits |
| --- | --- | --- |
| `search` | Matches in equipment, work orders, documents, and shift log entries | Query at least 2 characters, 5 matches per type by default, up to 10 |
| `list_equipment` | Equipment summaries and field values by label | 20 per page by default, up to 50 |
| `get_equipment` | Equipment details, labeled fields, and measurement parameters | One equipment ID or tag |
| `get_readings` | Readings oldest first in the requested window | 24-hour default, 1–168 hours, 50 readings by default, up to 100 |
| `list_shift_log_entries` | Shift log entries, comment counts, and attachment names | 20 per page by default, up to 50 |
| `list_work_orders` | Work orders, filtered to open by default | 20 per page by default, up to 50 |
| `get_work_order` | A single order with its description and newest comments | Up to 20 comments |
| `list_documents` | Document and current-version metadata | 20 per page by default, up to 50 |

Pages start at 1. Each tool result is capped at about 20,000 serialized characters, and individual text fields are capped at 400 characters. If a page is shortened by the size cap, request a smaller page size. Use `next_offset` to continue reading a time series.

Try these questions with the fictional Northbrook Works demo.

- What is P-101, and what measurements and limits are configured for it?
- Show P-101 flow readings over the last 24 hours and flag any values outside the recorded limits.
- Find open work orders, shift log entries, and document metadata for P-101 at Northbrook Works.

## Troubleshooting

- **401** usually means the key expired or was revoked. Create a new read-only key and update the AI app's configuration.
- **403** means the key needs the relevant read permission or access to the requested site or area.
- **Broad token refused** means the connection resolved to permissions beyond the viewer role. Check that Logentra is running in users mode and that the token is the viewer key. Open mode grants full access to unauthenticated requests when no global key is configured. The legacy global key also has full access. `LOGENTRA_MCP_ALLOW_BROAD_TOKEN=1` explicitly overrides this startup check and emits a warning.
- **Private CA** requires `LOGENTRA_CA_BUNDLE` set to the path of the PEM CA bundle. TLS verification stays enabled. HTTP connections to non-loopback hosts send the token in clear text.
- **Timeouts** can be adjusted with `LOGENTRA_MCP_TIMEOUT`. The default is 15 seconds and the maximum is 60 seconds.
- **Readings order** starts with the oldest row in the requested window. Narrow the window for a more recent starting point, or use `next_offset` to continue through it.
