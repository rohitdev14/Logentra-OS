# Modbus TCP edge connector (alpha)

Run `logentra-edge` on a dedicated edge host to poll configured Modbus TCP
points and submit readings to Logentra over REST. Each reading is stored in
Logentra with `source: modbus`. This is a separate client process. Install it
from a checkout with `pip install ".[modbus]"`. The optional extra shares the
`logentra-os` distribution, so the edge host also installs the server's core
dependencies. The connector imports and runs only its own client code.
Modbus RTU, ASCII, UDP and Modbus TLS are outside the alpha.

## Service user and key

In users mode, use a dedicated service user with the built-in `ingest` role.
With your administrator token in `ADMIN_TOKEN` and an HTTPS base URL in
`LOGENTRA_URL`, create the user using a unique password supplied as
`EDGE_SERVICE_PASSWORD`.

```sh
jq -n '{username:"northbrook-edge",role:"ingest",password:env.EDGE_SERVICE_PASSWORD}' |
  curl --fail-with-body -H "Authorization: Bearer $ADMIN_TOKEN" \
    -H 'Content-Type: application/json' -d @- "$LOGENTRA_URL/api/users"

curl --fail-with-body -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"role":"ingest","name":"edge northbrook-edge-1"}' \
  "$LOGENTRA_URL/api/users/$EDGE_USER_ID/api-keys"
```

Set `EDGE_USER_ID` to the returned user ID before issuing the key. Add
`site_id` and optionally `area_id` to the user request to scope it. Provision
equipment and parameter definitions before commissioning. An unscoped
`readings.write` key can implicitly create missing parameters on existing
equipment. A scoped ingest key needs preconfigured parameters.

Set the returned key as `LOGENTRA_TOKEN` in the edge environment. Keys expire
after the server's configured lifetime (90 days by default). To rotate,
create a new key, update the edge environment and restart. Verify delivery
before revoking the old key.

The connector requires HTTPS outside loopback. Set `LOGENTRA_CA_BUNDLE` to
a PEM trust bundle for a private CA. TLS verification stays enabled.
`LOGENTRA_EDGE_TIMEOUT` is the HTTP timeout in seconds (default 15, maximum
60). Open mode, the legacy global key and broader tokens are refused by
default. `LOGENTRA_EDGE_ALLOW_BROAD_TOKEN=1` overrides that check with a
warning. `LOGENTRA_EDGE_ALLOW_HTTP=1` permits non-loopback HTTP and warns
that both the token and readings travel in clear text. Keep endpoints and
credentials in the environment. A `token` field in the point map is invalid.

## Point map and commissioning

The fictional [Northbrook Works point map](../examples/edge/northbrook-point-map.yaml)
shows flow on `P-101` at `192.0.2.10`. Use YAML or JSON and keep `edge_id`
stable. Buffer paths are relative to the map. Specify up to 50 devices and
500 points. Device IDs are unique and point IDs are unique across the map.
Map each equipment and parameter pair once. Supply exactly one of `tag` or
`equipment_id`, and use the server's exact parameter key and configured unit.

Use zero-based protocol addresses. A manual's holding register 40101 often
corresponds to address 100. Confirm the address convention with the device
manual. Choose `coil` or `discrete` with `bool`, or `holding` or `input`
with one of the signed, unsigned or floating register types in the example.
Registers use Modbus byte order. For values spanning multiple registers,
configure `word_order` as `big` or `little`. The engineering value is
`raw * scale + offset`. Invalid values and read failures produce no reading.
The minimum point interval is five seconds. Use 60 seconds or more where
practical. Logentra is a logbook and every accepted reading is stored.

```sh
logentra-edge validate --config northbrook-point-map.yaml
logentra-edge check --config northbrook-point-map.yaml
logentra-edge run --config northbrook-point-map.yaml
logentra-edge status --config northbrook-point-map.yaml
```

`validate` checks the map offline. `check` verifies the server and token
and displays the raw and scaled readings from each configured point. It
leaves the local buffer and server readings untouched. Commission against a
simulator or non-critical device first, one point at a time. Use test
equipment for the first end-to-end push. An incorrect scale can trigger
out-of-range events, webhooks and automatic work orders.

The timestamp comes from the edge host's UTC clock when the device replies.
Keep that clock trustworthy. The connector warns about a difference from
the server's HTTP Date header and reports the last difference in `status`.
The warning leaves sample timestamps unchanged.

## Delivery and failure handling

The local SQLite buffer uses WAL with `synchronous=NORMAL`. Power loss can
lose the most recent readings. During an outage, the connector keeps polling
and retries stored payloads with backoff. The buffer drops the oldest
readings past the row or age limit, and the drop counter survives restarts.
The same sample key is reused on retries. If the clock moves backwards,
samples at or before the point's last queued millisecond are dropped. The edge
logs a warning at most once per minute and counts each dropped sample in
`status().duplicate_total`.

The newest 1,000 dead letters are retained. Five consecutive permanent
rejections suspend a point until restart and appear in `status`. On a 401,
the edge pauses delivery and checks again after backoff while continuing to
buffer. A 403 triggers a permission check. If the key still has
`readings.write`, the denial is handled for the affected reading. If the key
lost that permission, delivery pauses as for a 401. Device failures back off
independently. Late polls skip missed intervals.

A proxy's non-JSON 4xx response follows the same handling as a JSON response.
A permanent rejection dead-letters a single reading or splits a larger batch
to isolate the rejected reading. HTTP 413 halves the batch size. HTTP 408 and
429 still retry.

## Deployment and OT safety

The connector issues Modbus read functions 1 through 4. Run it on a dedicated
edge host in the plant network segment that can reach the controllers.
Allow only the Modbus TCP flows needed to reach configured device addresses,
plus outbound HTTPS to Logentra. The edge needs no inbound ports. The
controller network should have no route to Logentra. A device may limit
connections, so the connector holds one connection per device. The edge
does not control equipment or provide a safety function. Readings can be
late or missing.

For systemd, give a dedicated user access to the map and virtual environment
and write access to the buffer directory. Store the connection settings in
a root-owned `EnvironmentFile` with mode 0600.

```ini
[Unit]
Description=Logentra Modbus edge
After=network-online.target
Wants=network-online.target

[Service]
User=logentra-edge
Group=logentra-edge
WorkingDirectory=/var/lib/logentra-edge
EnvironmentFile=/etc/logentra-edge/edge.env
ExecStart=/opt/logentra-edge/bin/logentra-edge run --config /etc/logentra-edge/points.yaml
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Use an absolute buffer path under `/var/lib/logentra-edge` with this unit.
On Windows, set the same environment variables and run the same
`logentra-edge run --config FILE` command.
