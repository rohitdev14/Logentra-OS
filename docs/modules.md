# Extension modules

An installation can enable trusted Python packages through `modules.enabled`.
Put bundled packages under `logentra_server/modules/<name>/`. Add directories
containing external module packages to `modules.search_paths`. The environment
equivalents are `LOGENTRA_MODULES` and `LOGENTRA_MODULES_PATH`, both comma-separated.
The bundled `pm_schedules` module is enabled when the list is omitted.
An explicit list replaces the default. Use `modules.enabled: []` or an empty
`LOGENTRA_MODULES` for a fresh core-only installation.
Module names are stable lowercase slugs. The server imports only enabled
packages and rejects unknown names and ambiguous package locations.

Export a `MANIFEST` using `logentra_server.modules.ModuleManifest` from the
package's `__init__.py`. The registry is process-wide. Use a single module
configuration per server process and configure web, worker and migration commands
consistently. Tests can use `modules.use_modules(settings)` to restore the previous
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

`logentra_server/modules/pm_schedules/` uses the module hooks for calendar plans,
occurrence migrations, the Operations page, the generation job, the
`WorkOrderClosed` subscriber, demo data and the user guide. Supervisors and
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

The next PM change will add meter-based recurrence through
`ReadingsRecorded`, with an optional printable month view. The temporary-repair
and due-date register follows.
