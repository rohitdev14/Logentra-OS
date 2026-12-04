# Exports, API and connectors

Export copies, back up your data and connect tools that need to read or write Logentra data.

## Who this is for

An admin manages backups, access keys and integrations. Other roles can export or print within their access.

## Before you start

Choose whether you need a table, a printout or a backup. For a server recovery copy, back up the database and attachment storage together using the [operations instructions](../v0.7/OPERATIONS.md).

## Steps

### Export or print

1. In **Equipment**, select **Export CSV** or **Export Excel**.
2. In **Backup**, use **Equipment CSV**, **Equipment Excel**, **Logs CSV** or **Logs Excel**.
3. In **Handover**, select **Export CSV**.
4. On a record, a handover, **Log book** or **Trends**, choose **Print / PDF**.

### Export and import a JSON backup

1. Open **Backup** to see **Backup & starter packs**.
2. Select **Export JSON backup**.
3. For a restore, choose a mode in **On JSON import**.
4. Select **Import JSON…** and pick the file. Read the confirmation before applying it.
5. Use **Clear all data** only when you intend to clear the current data.

![The JSON export and import controls on the backup page.](images/10-backup.png)

### Use the API

Select **API docs** in the top bar to open `/docs` on your server.

### Manage API keys

1. In users mode, open **Users & roles**, then select **API keys** on the account row.
2. Enter a **Key name**, choose the account’s role or a narrower **Key role**, and select **Create key**.
3. Copy the key before closing the dialog. The secret is shown once.
4. To stop a key from working, find it in the list and select **Revoke key**.

In **Profile**, signed-in users can list and revoke their own keys. Creating keys requires **Users & roles** access.

### Set up an outbound webhook

1. Open **Integrations** under **Admin** with installation-wide `webhooks.manage` access.
2. Select **Add webhook**, enter the **Destination URL**, and select the events to send.
3. To sign deliveries, enter a **Signing secret** or select **Generate a signing secret**. Copy the secret from the dialog after saving. The app shows it once.
4. Use **Edit webhook** to change the destination or events, rotate the secret, or clear **Enabled** to stop deliveries. To keep the current secret, leave both secret controls empty.

### Check integrations and replay a delivery

1. In **Integrations**, check the MQTT connection, delivery worker, and delivery counts under **Deliveries and health**.
2. Select **View deliveries** on a webhook row or filter the delivery list by **Webhook ID** or **Delivery state**.
3. If a failed delivery offers **Replay**, enter a reason and select **Queue replay**. Replay is available for dead deliveries on enabled webhooks with fewer than three previous replays.

The deliveries API supports `webhook_id` and `state` filters. Use `page` and `page_size` for a paged response or omit `page` to use `limit` with the existing list response.

### Connect another tool

1. For MCP, use a read-only key for a viewer account. Follow the [MCP setup instructions](../mcp.md). The current menu is **Users & roles**.
2. For outbound webhooks, use [Integrations](#set-up-an-outbound-webhook) or configure startup webhooks in `config.yaml`. See the [operations instructions](../v0.7/OPERATIONS.md).
3. For MQTT, see the `mqtt:` section in [config.example.yaml](../../config.example.yaml).
4. For a Modbus TCP edge connector, see the [alpha edge connector guide](../edge.md).
5. For Grafana and Node-RED, see the [integration examples](../integrations.md).

## What happens next

A table export is ready to open in a spreadsheet. A JSON export is useful for moving the app data it contains. A recovery plan also needs a copy of the server's attachment storage.

## Common mistakes

- **Load fictional demo** replaces the current data with fictional demo data. For practice, use the Windows demo shortcut or `python run.py --demo`.
- Save API keys when shown and use the least access you need.
- Keep the backup somewhere separate from your running installation.

## Not in the app yet

- File and reading ingestion endpoints, `/api/ingest/file` and `/api/ingest/readings`, have no workflow screen. The **Import** page handles browser table imports separately.

Next: [Glossary](glossary.md) · [Back to the guide](README.md)
