# Changelog

All notable changes to this project are documented in this file.

## Unreleased

- Linked spare parts to equipment, added filtered catalog and inventory CSV exports, and showed issue and return history on work orders.

- Added a Parts tab to work orders for issuing and returning spare parts, with net quantities and links to the stock ledger.

- Added spare parts stock by storeroom, movement history, counts, transfers, minimum and reorder levels, negative-stock controls and balance checks with rebuild.

- Added the spare parts catalog, with seven standard units, site and area storerooms, and Operations and Admin screens.

- Added repeat-failure notices with adjustable thresholds, a supervisor inbox preset, and a Reliability this week section in the daily digest.

- Added Reliability in Operations with MTBF, MTTR, downtime, availability, Pareto, equipment failure history and site-local CSV exports.

- Added a Failure tab on corrective work orders with equipment, with optional close-out requirements and delete protection for used failure codes.

- Added the failure-code library with Problem, Cause, and Remedy lists, an Admin screen, and optional starter codes.

- Added a work type to work orders and an extension point that lets modules add close-out requirements, data and a tab to a work order.

- Added four notification rule presets with preview, apply, and removal controls.

- Added daily notification digests for email, the in-app inbox, and chat, with a site-local schedule and work-order and calendar PM snapshots.

- Added room notifications for Slack, Microsoft Teams Workflows, Google Chat, and JSON webhooks using the existing rules and delivery log.

- Added a rule-based in-app notification inbox with an unread bell, filters, and read and archive controls.

- Added rule-based email for work-order assignments and PM due and overdue events, plus a work-order assignment webhook.

## 0.8.6 – PM schedules, admin screens and email notifications

Back up before upgrading. This release adds database migrations: `0013_must_change_password` and `0014_notifications` in the core chain, and `pm_0001` and `pm_0002` for the bundled PM module. The Windows installer and launcher back up the database before pending migrations. Other installs migrate automatically at startup unless `auto_migrate` is off.

- **PM schedules.** Calendar-based plans with fixed and floating recurrence, a month calendar with a print view, and automatic work orders. Meter-based plans open work orders from readings, handle counter rollover, and respect open linked occurrences. Plan lists sort by the next due date, meter plans included.
- **Admin screens.** In-app user and role management, temporary password resets with a forced change at next sign-in, profile password and API key controls, and a filterable audit log. Server-side guards preserve access for the last active administrator.
- **Integrations and locations.** In-app webhook setup, delivery replay and integration health, a Settings area editor, and equipment site and area assignments. Deleting an area is refused while equipment, users, work orders, documents, roster entries, shifts, handovers or notification rules still use it, and deleting a site is refused while users or notification rules still use it.
- **Email notifications.** A core notification service with an email channel, rules by role, user or event target, per-user opt-out for non-mandatory types, throttling for repeated out-of-range readings, a delivery log with replay, and a test send. Nothing is sent until an admin adds a rule, and demo mode never sends. The SMTP password is write-only and not encrypted at rest; `LOGENTRA_SMTP_PASSWORD` overrides it. SMTP authentication with TLS set to `none` sends the password in clear text. Follow-up out-of-range emails include a “N similar since …” line. Recipient email addresses in the delivery log require `users.manage`. Notification links can open the matching view after sign-in.
- **User guide.** End-user guide in `docs/guide/` and on the project site, with screenshots from the fictional demo, and a Help link in the app.
- **Internal.** In-process event bus for webhooks, automatic work orders and notifications, with no change to webhook payloads. Extension points for modules, jobs, migrations and notification types. Pinned `opentelemetry-api` to 1.46.1 to keep FastAPI startup working; 1.46.0 is incompatible.
- **Small fixes.** PM meter interval and rollover inputs reject zero. The Settings page shows the QR address card only to users who can change it. Removed an unused screenshot.

## 0.8.5 – Windows installer beta

Back up before upgrading. This release has no database migration.

- **Windows installer (beta).** An unsigned per-user installer runs Logentra on loopback and stores the SQLite database and attachments under `%LOCALAPPDATA%\Logentra`. The launcher backs up the database before pending migrations. Uninstall keeps data by default.

## 0.8.4 – Demo mode and landing page

Back up before upgrading. This release has no database migration.

- **One-command fictional demo.** `python run.py --demo` auto-migrates a throwaway SQLite database and seeds Northbrook Works in open mode on loopback. It leaves `data/` and configured databases untouched. It refuses explicit database or attachments overrides, the production profile, users mode, the worker role, and non-loopback binds.
- **Demo banner.** The app displays “Demo data — fictional” when the sample data is loaded.
- **Edge clock warning.** The connector logs dropped duplicate and backwards timestamps at most once per minute and keeps counting them in `duplicate_total`.
- **Edge proxy responses.** Non-JSON 4xx responses use the usual rejection and batch handling, including smaller batches on HTTP 413. HTTP 408 and 429 still retry.
- **Project site.** A landing page is published with GitHub Pages from `site/`. It uses self-hosted fonts and makes no third-party requests.
- **Project site polish.** The landing page adds a star ask, Windows / Mac / Linux install tabs, a phone screenshot of QR quick entry, and a coming item for a browser-installable mobile app in Q1 2027.
- **Dependency bump.** Alembic is updated from 1.16.5 to 1.20.1.

## 0.8.3 – Modbus edge connector (alpha)

Back up before upgrading. This release has no database migration. The edge connector is an alpha, optional client and is not installed in the server image. The built-in `ingest` role is added to existing databases at startup.

- **Read-only Modbus TCP edge connector (alpha).** `logentra-edge` is a separate client process. Install it with the optional `modbus` extra (`pip install ".[modbus]"`). It polls the points in a YAML or JSON point map and pushes readings to Logentra over REST with `source: modbus`. It issues Modbus read function codes 1 to 4 only, and the code and tests enforce that. Subcommands: `validate` (offline), `check`, `run` and `status`. See `docs/edge.md` and `examples/edge/northbrook-point-map.yaml`.
- **Built-in `ingest` role.** It grants `readings.write` only, for dedicated service users and API keys. Site and area scope still apply.
- **Store-and-forward outbox.** Readings go into a bounded local SQLite buffer. Retries resend byte-identical payloads under a stable idempotency key, so a lost response cannot create a duplicate. Rows the server skips (for example an unknown equipment tag) are dead-lettered with their reason, and the newest 1,000 dead letters are kept. A point is suspended after five consecutive rejections. A 401, or a 403 where the key has lost `readings.write`, pauses delivery and keeps the data buffered.
- **Broad tokens refused.** The edge refuses open mode, the legacy global key and any token with permissions beyond `readings.write`. `LOGENTRA_EDGE_ALLOW_BROAD_TOKEN=1` overrides this with a warning. TLS verification always stays on, and `LOGENTRA_CA_BUNDLE` supports a private CA.
- **MCP TLS error message.** The MCP bridge now detects certificate verification failures anywhere in a chained connection error, so the TLS hint appears in more cases.

Known limits of the alpha:

- Modbus TCP only. RTU, ASCII, UDP and Modbus TLS are not supported.
- The minimum point interval is 5 seconds.
- Logentra is a logbook, not a historian. Every accepted reading is stored, so choose intervals accordingly.
- A clock that moves backwards causes readings at or before the point's last queued time to be dropped as duplicates.
- A non-JSON 4xx response from a proxy is retried and is not treated as a rejection.
- The `modbus` extra shares the `logentra-os` distribution, so the edge host also installs the server's core dependencies.
- The connector does not control equipment, and readings can be late or missing.

## 0.8.2 – Read-only MCP server

Back up before upgrading. This release has no database migration. The MCP bridge is optional and is not installed in the server image.

- **Read-only MCP bridge.** `logentra-mcp` is a local stdio bridge for MCP-compatible AI apps such as Claude Desktop and Cursor. Install it with the optional `mcp` extra (`pip install ".[mcp]"`). It has eight GET-only lookup tools: `search`, `list_equipment`, `get_equipment`, `get_readings`, `list_shift_log_entries`, `list_work_orders`, `get_work_order` and `list_documents`. Each is annotated read-only, paginated with a hard limit, and returns allowlisted fields only (no file paths or file contents). See `docs/mcp.md`.
- **Read-only keys.** API key creation accepts `role` or `role_id`, and the Users page has a **Read-only key** button that issues a `viewer` key. A key's effective permissions are its role's permissions intersected with its user's, so a key can narrow its user's access and can never widen it. A key still inherits the user's site and area scope.
- **Broad tokens are refused.** On startup the bridge checks the token's effective permissions and refuses any token beyond the built-in `viewer` set, including open mode and the legacy global key, unless `LOGENTRA_MCP_ALLOW_BROAD_TOKEN=1` is set (it then warns).
- **TLS is always verified.** There is no skip-verify option. Set `LOGENTRA_CA_BUNDLE` to use a private CA.
- **Key changes are audited.** Key revocation is now written to the audit log. Key creation records the key's name, role and expiry, never the key itself.
- **Behaviour to know about.** A key keeps its own role, and its effective access can narrow when the owning user's role changes. For example, a technician's key stays at technician level even if the user is later promoted to admin, and drops to read-only if the user is made a viewer. Deleting a custom role revokes the keys tied to it.

## 0.8.1 – Migrations, process roles and storage

Back up before upgrading. Production Compose now runs a one-shot `migrate` service before the app starts, and sets `LOGENTRA_AUTO_MIGRATE=off` on the app. If that service already exited successfully, re-run it before starting the upgraded app: `docker compose -f compose.yaml -f compose.production.yaml --profile postgres run --rm migrate`. Standalone installs and the base Compose setup still apply pending migrations on startup by default.

- **Migrate command and process role.** `python run.py migrate` applies pending Alembic migrations; `python run.py migrate --check` prints the current and head revisions and exits 1 if an upgrade is needed. `LOGENTRA_ROLE` is `all` (default: HTTP and in-process background jobs), `web` (HTTP only), or `worker` (background jobs only, no HTTP). `LOGENTRA_AUTO_MIGRATE` defaults to `on`.
- **Local attachment storage.** `LOGENTRA_STORAGE` is `local`. `LOGENTRA_ATTACHMENTS_DIR` defaults to `data/attachments`. Uploads, downloads, evidence verification and recovery share this directory. Existing attachment keys and on-disk layout are unchanged.

## 0.8.0 – Security and reading format

Back up before upgrading. Alembic applies `0012_reading_contract` on startup. It only adds columns, and downgrading removes them.

### Security

- **Central authorisation.** Shared permission and object-scope checks now cover every API route, with a generated route-policy reference (`docs/v0.7/permissions.md`) and role-matrix regression tests.
- Document uploads and link changes require read access to linked equipment, records, or work orders for every account, including accounts with global scope.
- Work-order permissions:
  - Admins can delete any work order in scope.
  - Supervisors can delete open work orders in their scope.
  - Technicians can delete only their own open, unassigned work orders.
  - Deletions are audited with the title, status and actor.
  - A mixed edit is checked separately for its details, status and assignee before anything is saved.
- Public QR pages show a generic sign-in form for valid, unknown, and replaced codes, and no equipment details before sign-in.
- New `LOGENTRA_API_DOCS=on|off` setting. The default is `on`; the production Compose overlay and `.env.example` set it to `off`.
- Spreadsheet exports escape cells that a spreadsheet could run as formulas. Plain numbers, including negative numbers, are unchanged.
- File uploads are checked by content type and size and are rejected with 415 or 413.

### Reading format

- Readings carry a `unit`, a `quality` (`good`, `uncertain`, `bad` or `substituted`) and a `source` (`manual`, `qr`, `import`, `api`, `mqtt`, `modbus` or `demo`). See `docs/v0.7/reading-contract.md`.
- An optional `idempotency_key` makes API retries safe. A retry with the same key and payload is not stored twice; the same key with a different payload returns 409.
- Existing clients keep working unchanged. Existing readings keep their stored source values, including legacy ones such as `webhook` and `load`. New webhook readings use `api`.
- Reading CSV exports keep their original columns and append `unit,quality,idempotency_key`.

### Security tooling

- Documented supported versions, private vulnerability reporting, and self-hosted deployment scope.
- Added a Bandit severity gate and a non-blocking Ruff baseline artifact to CI.
- Added Gitleaks secret scanning and Trivy vulnerability scanning of the built app image.
- Configured weekly Dependabot updates for Python dependencies, workflow actions, and Docker images.
- Added a minimum Python test coverage threshold and CodeQL analysis for Python and JavaScript.

## 0.7.1 – Site time and record approval

- Log book times are now stored in UTC and shown in the site's timezone. Out-of-range readings from the desktop log book now appear in the shift handover.
- Back up before upgrading. Set each site's timezone in Settings → Sites, or set `LOGENTRA_TIMEZONE` or the `timezone` field in `config.yaml` before upgrading. The upgrade converts existing desktop, import and demo readings to UTC using that timezone.
- API and webhook `ts` values use UTC with a `Z` suffix. The `date` and `time` fields use site-local time.
- JSON backup imports preserve `ts` values with an explicit offset and use site-local `date` and `time` for older logs. The `reading_timezone_backfill` table retains original wall times for downgrade.
- Records can be submitted for approval, approved or returned. Approved records are locked except for punch close-out by users with `records.write` in scope. Supervisors and admins have the new `records.approve` permission.
- Each record has an audit trail.
- Audit entries for punch close-out on approved records store the username as the actor.
- Alembic applies `0010_record_approval` and `0011_site_timezone` on startup.

## 0.7.0 – QR tags and shift handover

- Print equipment QR tags on A4 21-up sheets. Scanning a tag opens the equipment's phone entry form or compact table with live limit checks, notes, photo uploads, and revocable phone sign-in.
- Configure site shift patterns, crews, rosters, log categories, and handover timers. The append-only shift log supports amendments and attachments, with automatic handover items for out-of-range readings, priority work orders and open punch items.
- Sign off a frozen version of the handover, mark items seen, ask and answer questions, acknowledge with unseen items or return with a reason. In-app and webhook notifications cover reminders and escalation. History is searchable and handovers can be printed or exported to CSV.
- Alembic applies `0008_qr_tags` and `0009_shift_handover` on startup. Back up the database and attachments before upgrading. See [upgrade and setup](docs/v0.7/OPERATIONS.md).

**Upgrading the HTTPS profile.** Set `LOGENTRA_PUBLIC_HOST` to the hostnames or IPs users open before starting the production Compose overlay. Use spaces between hosts and omit ports. See the [HTTPS upgrade instructions](docs/v0.7/OPERATIONS.md#upgrading-the-https-profile).

## 0.6.1 – maintenance update

Upgrading from 0.6.0 needs no database changes: pull the new version, rebuild, and run `docker compose up -d` as before.

- **Backup and restore in one command.** A new `recovery` service in Docker Compose backs up and restores your data as the normal app user, with no special Docker permissions. Restoring over an existing installation keeps your previous files as a safety copy. See the [recovery guide](docs/v0.6/RECOVERY_GUIDE.md).
- **Friendlier sign-in limits.** Only wrong passwords count towards the limit, and a successful sign-in resets it. People signing in through the same server no longer share one limit. If someone does hit it, the sign-in screen says how many seconds to wait and lets them try again when the time is up.
- **Clear "already exists" messages.** Adding a site, area, role, user, work order or work-order rule that already exists now says so, instead of showing a server error.
- **Faster on larger servers.** Production installs on PostgreSQL use three app workers on machines with four or more CPUs, so lists and search stay quick with more people online.
- **Updated images and build tooling.** The database and web proxy images are pinned to exact builds, the database runs under its own user, and the automated checks use the latest GitHub Actions.

Engineering notes for this release are in [docs/v0.6/KNOWN_ISSUES.md](docs/v0.6/KNOWN_ISSUES.md).

## 0.6.0 – production hardening

Production Compose overlay, scoped authorization, recovery tooling, and performance and operations fixes for a first 0.6 stable candidate. This commit does not create a git tag.

- Production profiles, loopback standalone limits, CORS configuration, login throttling, API key expiry and scoped data guards.
- Catalog generations, record and document concurrency checks, checksum verification and signed evidence protections.
- Queued webhook delivery, retry and dead-letter states, MQTT reconnect and integration health.
- Non-root containers, native backup/restore, regression coverage and browser save-conflict feedback.
- Sample backup with an out-of-range reading and operator note, plus an import round-trip test (suggested by @jul1anodev on X).
- New logo and tagline.
- Restored attachment trees are chowned to UID 10001 (or `--owner` / `LOGENTRA_ATTACHMENTS_OWNER`) and left readable by the application user.
- Alembic 0007 adds PostgreSQL `pg_trgm` and btree indexes, cheaper list counts, exact-match search predicates, connection pooling and two production workers. Operators can profile with `pg_stat_statements` and `scripts/explain_hot_paths.sql`.
- Documents inherit `site_id` and `area_id` from linked equipment when those fields are omitted.
- Container bases are pinned to `python:3.12.16-slim-trixie`, `postgres:17.12-alpine3.24` and `nginx:1.30.8-alpine3.24`, with `apt-get upgrade` during the app image build.
- Health checks have a `start_period`, the app image includes `postgresql-client`, and the deployment guide documents iptables-legacy versus nft FORWARD issues.

See the [release report](docs/v0.6/RELEASE_REPORT.md) and [deployment guide](docs/v0.6/DEPLOYMENT_GUIDE.md).

## 0.5.0 – early release

The product is named **Logentra OS** (Logbook + Engineering + Traceability). Display name, short name, and tagline live in [`logentra_server/branding.py`](logentra_server/branding.py). The Python package directory is now `logentra_server` (a `logbook_server` import shim remains). User-facing environment variables are `LOGENTRA_*`; the older `LOGBOOK_*` names are still accepted as a deprecated fallback.

A rebuilt web UI (light and dark) and a document approval workflow so technicians can submit test sheets, reports, and photos for sequential sign-off.

- Modern sidebar UI with cards, status pills, a Kanban work-order board, and an annotated trend chart on the dashboard
- Light (indigo accent, Linear/Notion-like) and dark (industrial control-room, cyan/amber) themes via CSS variables, toggled in the top bar, remembered in `localStorage`, defaulting to the OS `prefers-color-scheme`
- Product name **Logentra OS** comes from `logentra_server/branding.py`
- Documents with versioned files under `data/attachments` (sha256, MIME, size), linked to equipment, a record, or a work order
- Admin-defined approval routes (ordered steps by role or named user, optional document-type / site rules)
- Submit → approve / reject (comment required) / return for changes; resubmit creates a new version and restarts the route; the approved version is locked read-only
- Timestamped comment / audit trail and webhook events `document.submitted`, `document.step_approved`, `document.approved`, `document.rejected`, `document.returned`
- Permissions `documents.read`, `documents.upload`, `documents.approve`, `routes.manage`
- “My approvals” queue and a dashboard KPI; REST API for upload, submit, decide, and query (so agents and IoT tools can participate)
- UI for document detail (PDF/image preview, stepper, comment thread, action buttons, submit panel) and route management
- Alembic migration `0003_v05`

## 0.4.0 – early release

On-prem users, roles, work orders, and scale provisions so a site can run Logbook as an open-source alternative to a paid CMMS/Cx cloud app.

- Users, built-in roles (admin, supervisor, technician, viewer), and custom roles built from a permission list (`equipment.read/write`, `workorders.create/assign/close`, `users.manage`, `signoff`, …)
- Optional site/area scoping on users and equipment
- Password hashing (PBKDF2-SHA256), opaque session tokens, and API keys bound to a user or role
- First-run bootstrap admin via `LOGBOOK_BOOTSTRAP_ADMIN_*` or `python run.py create-admin`
- Backward-compatible **dev / single-user mode** (`auth_mode: open`, the default) so the standalone experience still works with no login
- Audit log records the acting user
- Work orders: REST CRUD, status workflow open → in_progress → on_hold → done → closed, priority, due date, linked equipment / reading / annotation / punch, comments, attachment metadata, labour/time notes
- Optional auto-create from out-of-range readings (rule per equipment/parameter, off by default)
- Webhook events `workorder.created`, `workorder.updated`, `workorder.closed`
- UI screens for login, work-order list/detail/create, and users/roles, with permission-aware controls
- Server-side pagination, filtering, and search on list endpoints; bulk equipment endpoint
- Alembic migrations (initial v0.3 schema + v0.4 upgrade) so the schema can be appended as more users and equipment are onboarded
- Indexes on equipment tag/site and `readings(equipment_id, parameter_key, ts)`, plus an `out_of_range` flag for event queries
- Load-test script (`scripts/load_test.py`) for 5,000 equipment and a realistic volume of readings
- Product name centralised in `logentra_server/branding.py` (still the Logbook placeholder; likely PlantOps later)

## 0.3.0 – early release

First public tree of the database-backed Logbook.

- Local FastAPI server with a SQLite default (PostgreSQL via connection string)
- REST API (OpenAPI / Swagger) for equipment, templates, records, readings, ingest, export, audit, and outbound webhooks
- Optional API key authentication
- Time-series readings indexed by equipment, parameter, and timestamp, with limit snapshots, annotations, and unacknowledged out-of-range events
- IoT webhook ingest and optional MQTT subscriber
- Outbound webhooks when a new reading is out of range
- UI from v0.2, talking to the API instead of `localStorage`
- Import a v0.2 JSON backup (`POST /api/migrate/v2` or Backup in the UI)
- Optional starter packs: generic plant equipment, and a generic semiconductor-utilities pack
- This repository also ships the v0.2 offline single-file app at `standalone/Logbook.html`

## 0.2.0

Offline single-file HTML app (no server): user-defined equipment columns and record templates, log book, SVG trends, annotations, CSV/Excel import, JSON backup, optional starter packs. Included here for people who want a no-install logbook or a path to migrate into later versions.
