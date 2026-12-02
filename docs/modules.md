# Extension modules

An installation can enable trusted Python packages through `modules.enabled`.
Put bundled packages under `logentra_server/modules/<name>/`. Add directories
containing external module packages to `modules.search_paths`. The environment
equivalents are `LOGENTRA_MODULES` and `LOGENTRA_MODULES_PATH`, both comma-separated.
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

## First product module

PM schedules will be the first real module, followed by the temporary-repair
and due-date register. Put its manifest in `logentra_server/modules/pm_schedules/`
and mount routes and policies under `/api/pm_schedules/`. Grant permissions such
as `pm.read` and `pm.write` to admin and supervisor. The Operations slot will
open a page registered through `LogentraModules` for the plan list, plan form,
due and overdue work, and a basic calendar.

Put plans and occurrences on a separate Alembic branch. Use a job to create due
work orders idempotently with `source="pm"`. Subscribe to `WorkOrderClosed` to
set the next due date on floating plans, and to `ReadingsRecorded` when adding
meter-based triggers. Use the demo and guide hooks for a fictional PM plan on
P-101 at Northbrook Works and its guide page.
