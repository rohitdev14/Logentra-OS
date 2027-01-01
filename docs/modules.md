# Extension modules

An installation can enable trusted Python packages through `modules.enabled`.
Put bundled packages under `logentra_server/modules/<name>/`. Add directories
containing external module packages to `modules.search_paths`. The environment
equivalents are `LOGENTRA_MODULES` and `LOGENTRA_MODULES_PATH`, both comma-separated.
The bundled `pm_schedules`, `reliability` and `spares` modules are enabled when the list is omitted.
An explicit list replaces the default. Use `modules.enabled: []` or an empty
`LOGENTRA_MODULES` for a fresh core-only installation.
Module names are stable lowercase slugs. The server imports only enabled
packages and rejects unknown names and ambiguous package locations.

Export a `MANIFEST` using `logentra_server.modules.ModuleManifest` from the
package's `__init__.py`. The registry is process-wide. Use a single module
configuration per server process and configure web, worker and migration commands
consistently. After applying migrations for `pm_schedules`, `reliability` or `spares`,
keep the module enabled for that database. Removing it makes revision checking
raise `MigrationRequired` and leaves the migration command unable to locate the
applied revision. Re-enable the module in the same configuration for both the
server and migration command to recover. Tests can use `modules.use_modules(settings)` to restore the previous
configuration at exit.

- Declare permissions and optional `role_grants` by built-in role. Admin receives
  the union of core and module permissions. Role grants are synchronized at startup.
- Declare a `router_factory(get_db, get_principal, settings, storage)`. Its
  relative routes are mounted under `/api/<name>`. Declare method and full path
  policies in the manifest. The app applies the declared authentication,
  permissions and scope eligibility. Handlers implement resource and conditional
  checks using the same authorization helpers as core.
- Supply `register_subscribers(bus)` to react to domain events. Core subscribers
  register first, followed by modules in configuration order. Subscribers run in
  the caller's session and transaction. See [Domain events](events.md).
- Supply named job factories taking `(session_factory, settings)`. Each job
  implements `start()` and `stop()`. Jobs start after webhook delivery and handover
  escalation in all-in-one and worker processes, and stop in reverse order.
- Declare `metadata` and `versions_path` for tables owned by a module. The first
  revision uses `down_revision = None`, `branch_labels = ("<name>",)` and
  `depends_on` set to the current core head. Later revisions extend that branch.
  Run `python run.py migrate` to upgrade enabled branches. Revision checks compare
  the effective heads Alembic stores in the database. Keep packages with applied
  migrations configured when opening that database.
- Add a `NavSlot` in Operations or Admin with a view key such as
  `example.list` and a permission. Bootstrap returns slots visible to the caller.
  Put browser assets in `assets_path` and declare the entry `script` relative to
  it. Scripts call `LogentraModules.register(view, renderFn)` to supply a page
  renderer. Assets are served from `/modules/<name>/`.
- Provide `seed_demo(context)` for fictional data. The context includes the active
  session, storage, actor, user ID and core demo equipment IDs. The seeder should
  support repeated demo loads and let the caller commit its changes.
- List Markdown files in `guide_pages`. Build with
  `python scripts/build_guide.py --include-modules --output <directory>` to preview
  the enabled module pages with the core guide.

## PM schedules

The PM manifest registers PM due and PM overdue through its notification types. These events use the existing email rules when the module is enabled.

`logentra_server/modules/pm_schedules/` uses the module hooks for calendar and meter plans,
occurrence migrations, the Operations page, the generation job, the
`WorkOrderClosed` and `ReadingsRecorded` subscribers, demo data and the user guide. Supervisors and
admins can manage plans. Technicians can read them.

Plan routes are under `/api/pm_schedules/`. Use `GET /plans` with optional
`equipment_id`, `active`, `due` and `overdue` filters, `POST /plans` to add a
plan, and `GET`, `PATCH` or `DELETE /plans/{plan_id}` for individual plans.
`GET /options` supplies scoped form choices. `GET /calendar?from=&to=` takes
a half-open range of local dates. Deactivation leaves generated work orders in
place. Deletion returns 409 while an order still needs closing. Equipment
deletion clears the equipment link and prevents the plan from generating work.

Fixed recurrence advances from its schedule. A monthly plan uses the original
day where possible and the last day of shorter months. Floating recurrence
advances from a work order's actual closing time. If that date already has
a completed or skipped occurrence, it advances by another interval. The
equipment's site timezone determines local dates. Dates entered without times start at local midnight.
An ambiguous wall time uses the first occurrence, and a time in a DST gap
moves forward by the gap. Stored instants use UTC.

The next active slot appears on the calendar before it opens. The generator
locks one plan per transaction, uses the unique plan and due instant to locate
the occurrence, and links its work order before committing. A fixed plan that
is behind opens one job for the latest eligible slot and marks earlier unopened
slots skipped. Floating plans wait for close.
Linked templates are referenced by name in generated work orders.

Meter plans choose a single equipment parameter. The trigger is set on
creation. Create a new plan to change between calendar and meter scheduling.
The synchronous readings subscriber ignores bad readings and opens at most
one job per plan per ingest. Quiet ingests still create work orders and
suppress their creation webhooks.

Meter progress uses continuous values for configured rollovers. A drop from
the top quarter of the modulus to the bottom quarter wraps the counter.
Other drops reset the baseline and preserve the remaining units when possible.
Closing the order sets the next threshold to the latest accepted reading plus
the interval. Repeated numeric thresholds that already have a completed or
skipped occurrence advance by whole intervals when reached. If two cycles
would share the same calendar timestamp, the next distinct reading timestamp
can open the new cycle.

Use Print on the month calendar for a browser print view. The temporary-repair
and due-date register follows.

## Notification types and channels

A module can register `notification_types` and `notification_channels` in its
`ModuleManifest`. The registries close with the event bus. Use a unique,
module-prefixed type key and declare the event classes, permission, and
default throttle in a `NotificationType`. Its `build(db, event)` returns a
`Draft` with a subject, declared fact lines, site and area, a relative link and
a stable dedupe key. Add recipient hints such as `assignee` when available.
Use `notifications.notify(db, type_key, draft)` through the
`logentra_server.notifications` package for sources outside the event bus.

A channel’s `scope` defaults to `user` and identifies how its destination is resolved. Its optional `inline` hook writes the destination inside the fan-out transaction and marks delivery complete without queuing it for the worker.

A channel with `scope="room"` queues one delivery per matching rule with no individual recipient.
Set `net=True` to receive the outbound network policy as a fifth argument to `send`.
The optional `classify` hook returns a retry decision, a safe error message and optionally a delay in seconds.
The optional `describe` hook returns a display label such as a hostname.
The optional `validate_secret` hook checks supplied secret values before saving a channel.

Register a `DigestSection(key, title, permission, build)` in the manifest's `digest_sections` tuple to add a daily summary section. The builder receives the database, a recipient with a location-scoping helper, and the current UTC epoch, and returns plain fact lines without contact information.

Register a `NotificationPreset` in the manifest’s `notification_presets` tuple with the required channel slots and the ordinary rules to create. The shared rule validator checks the expanded rules and skips notification types and roles that are unavailable.

A `NotificationChannel` declares the public configuration fields, validates
configuration, resolves the destination from the user, and sends a rendered
message. Keep credentials in the separate write-only secret argument. Avoid
network calls in event builders and recipient resolution. Installs need a
configured rule before a registered type sends any message.

## Work-order extensions

Set `ModuleManifest.work_order_extensions` to a tuple of `WorkOrderExtension` descriptors from `logentra_server.work_order_extensions`. Each descriptor has a unique `<module>.<name>` key, title, permission, optional `applies(order)` predicate, and a `host` of `work_order`. A module for failure codes, spares or temporary repairs can use this contract.

- `guard(db, order, transition, principal)` returns `Requirement(code, message, panel=None)` values. `Transition(from_status, to_status, forced=False)` describes the request. Guards run before mutations, including for administrator overrides, and must be read-only. An illegal transition is rejected before guards run. Direct creation in the done or closed state is exempt. A blocked transition returns HTTP 409 with `detail` and a `requirements` list of objects containing `code`, `message`, and `panel`.
- `payload(db, orders)` runs once per applicable batch and returns a mapping from order ID to JSON-compatible data. Keep the hook read-only. Applicable data appears under `extensions` in detail responses when the caller has the extension permission. System webhooks also carry the data without a user permission filter. Omit confidential data that should stay inside the installation.
- `panel=True` requires a manifest script. Bootstrap lists the visible tabs in `workOrderPanels`. In the script, call `LogentraModules.registerWorkOrderPanel(key, {render, bind})`. The `render(order, ctx)` callback returns HTML and optional `bind(root, order, ctx)` runs after render. Context exposes `can(permission)`, `esc(value)`, panel-specific `requirements`, and `reload()`. For extra data, use the module’s own API via `LogbookAPI.shiftRequest`.

## Reliability

The bundled `reliability` module owns the installation-wide failure-code library. It ships with Problem, Cause and Remedy dimensions. Use `/api/reliability/dimensions`, `/api/reliability/codes` and `/api/reliability/codes/starter` to read the library, manage dimensions and codes, or load the starter set. Supervisors and technicians receive `reliability.read` and `reliability.record`. Library writes require installation-wide `reliability.manage` access. The Failure extension adds a tab to corrective work orders with equipment.
Read the full record at `GET /api/reliability/work-orders/{wid}` with
`reliability.read` and `workorders.read`. Write it with
`PUT` on the same path using `reliability.record` and an existing work-order edit
permission. `/api/reliability/settings` exposes `require_at` and `tracking_start`
for readers and permits installation-wide managers to change them.

Operations → Reliability uses five GET routes under `/api/reliability`, all
requiring `reliability.read`. The reports apply the caller’s equipment and
work-order scope. Filters are `from` and `to` (inclusive local dates, default
365 days ending today), `site_id`, `area_id`, `category` (case-insensitive exact
match), and `equipment_id`.

| Route | Result |
| --- | --- |
| `/metrics` | Total and groups by equipment (default), category, area, site or local month via `group_by`. |
| `/pareto` | The top 20 codes plus Uncoded, ranked by `by=count` or `by=downtime` for `dimension` (default `problem`). |
| `/failures` | Newest-first failure events with equipment, location, effective UTC times, downtime minutes and codes. Set `page` and `page_size` (default 50, maximum 200). |
| `/metrics.csv` | Group key and label, failure, restored and open counts, downtime, operating and window hours, MTBF and MTTR hours, availability and both low-sample flags. |
| `/failures.csv` | Work-order ID, equipment tag, site, area, failure and restoration times in UTC and site-local time, downtime minutes, and code and label for each active dimension. |

CSV downloads use UTF-8 with BOM, protect spreadsheet cells, omit failure
notes and set `X-Logentra-Truncated: 1` if more than 50,000 rows match.
Local timestamps use `YYYY-MM-DD HH:MM`.

Only Yes failure records on corrective orders with equipment count. The
observation window starts at the latest of the selected start, `tracking_start`
and equipment creation. It ends at the selected period end or now. A site’s
time zone sets the local date and month boundaries. Downtime merges overlapping
outages and clips them to the window. Operating hours are window hours minus
downtime. MTBF divides operating hours by failures, MTTR averages full
failure-to-restoration hours for restored failures, and availability divides
operating hours by window hours. Pooling uses the sum of the underlying hours
and counts. MTBF and MTTR flag samples below three. Monthly counts use failure
start dates, while downtime is clipped to each month. Pareto sums individual
outages, so it can exceed merged downtime.

The JSON reports include coverage counters for unanswered completed or closed
corrective orders linked to equipment, failures uncoded in any active required
dimension, invalid failure records with restoration before failure, and
corrective orders unlinked to equipment. Counts come from records. A record
flipped Yes, No, Yes publishes `FailureRecorded` twice and counts once.
Repeat-failure notices count saved failure records.

The `reliability.repeat_failure` notification type uses `FailureRecorded`
as the trigger to recheck the records for one equipment. It alerts on the
record that reaches the threshold in the rolling window. The settings
`repeat_failure_count` (default 3, range 2–50) and `repeat_failure_days`
(default 30, range 1–365) can be changed in Admin. The window excludes its
start and includes the triggering failure time. The outbox suppresses repeats
for the same rule, recipient and triggering order while the delivery history
exists and the rule's throttle applies.

The `reliability_repeat_failures` preset creates an immediate inbox rule for
supervisors. The `reliability.week` daily digest section shows pooled failures and
downtime from local Monday at midnight through the digest run, using the
recipient's or room rule's location. Both require `reliability.read` for user
recipients. A matching rule is needed for delivery. Demo mode never sends.

## Spare parts

The bundled `spares` module manages an installation-wide parts catalog and units
of measure. Storeroom visibility and writes follow the caller's site and area.
Storerooms without a site are visible to unscoped users.

The API lives under `/api/spares`. `GET /parts` supports pagination, search,
category, unit and active filters. Use `POST /parts` and `GET`, `PATCH` or
`DELETE /parts/{id}` to manage entries. Units and storerooms have list,
create and patch routes at `/units` and `/storerooms`. Unit and storeroom
codes are fixed after creation.

- `spares.read` opens the Spare parts screen and reads all three lists.
- `spares.stock` lets unscoped users create and edit parts.
- `spares.manage` manages storerooms and lets unscoped users manage units and delete parts.
- `spares.issue` allows issues and returns with work-order create or assign permission.

Supervisors receive read, stock and issue permissions. Technicians receive
read and issue permissions. Administrators receive all four.

Migration `spares_0002_stock_ledger` adds immutable movements and derived
stock levels keyed by part and storeroom. Only the demo loader resets isolated
demo openings. Quantities are integer thousandths internally. API clients
send numbers or decimal strings in the part's unit.

- Read scoped balances at `GET /stock` and history at `GET /movements`.
  Parts support `below_minimum` and `storeroom_id` filters and scoped totals.
- With `spares.stock`, use `PUT /stock/levels` to set or clear minimum and
  reorder quantities. Post a receipt, signed adjustment, transfer or absolute
  count to `POST /movements` with `part_id`, `storeroom_id`, `kind` and
  `quantity`. Transfers also require `to_storeroom_id`. Reuse the same
  `idempotency_key` when retrying a movement.
- Read `negative_stock` at `GET /settings`. Unscoped administrators can
  switch from `allow` to `block` with `PATCH /settings`, compare balances
  at `GET /integrity` and restore them using `POST /integrity/rebuild`.
  The rebuild reports any discrepancy in the last journal entry without
  changing that entry.

The `spares.parts` work-order extension batches net usage across the requested
orders. `GET /work-orders/{wid}/parts` returns net quantities, issue and return
history, and up to ten suggestions. Active linked parts come first, followed by
parts issued on previous orders for the same equipment. Issue
with `POST /work-orders/{wid}/parts` and return with
`POST /work-orders/{wid}/parts/return`. Write access also requires access to
the storeroom. Closed orders are read-only. Returns are capped by net usage
on the same order, part and storeroom. Movement history supports a
`work_order_id` filter.

The idempotency namespace covers stock and work-order movements. An unchanged
count with a key stores its request and original response in a
`spares_idempotency` audit entry. Retrying it after stock changes returns the
same response without adding a movement.


Migration `spares_0003_where_used` links equipment and parts. Read the parts for
an asset at `GET /equipment/{eid}/parts` or the accessible equipment for a part
at `GET /parts/{id}/equipment`. Part detail includes the equipment list and the
catalog supports an `equipment_id` filter. A caller with `spares.stock` can
`PUT` or `DELETE /equipment/{eid}/parts/{part_id}` within their equipment scope.
The optional note supports up to 500 characters. Link changes have their own
audit entries, and equipment deletion cascades to the links.

The UTF-8 exports `GET /parts.csv`, `GET /stock.csv` and `GET /movements.csv`
require `spares.read`. They use the corresponding list filters and storeroom
scope. The movement export omits notes, includes a local timestamp with its
UTC offset, and returns the newest 100,000 matching rows when capped. Capped
responses include `X-Logentra-Truncated: true`.
