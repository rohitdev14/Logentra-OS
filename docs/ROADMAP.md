# Roadmap

Logentra OS is an open-source logbook and computerised maintenance management system (CMMS). This plan can change. Follow progress on [GitHub](https://github.com/rohitdev14/Logentra-OS).

## Shipped

### v0.8.x

The current release is [v0.8.6](https://github.com/rohitdev14/Logentra-OS/releases/tag/v0.8.6). Highlights from the 0.8 series:

- **Preventive maintenance.** Calendar plans with fixed or floating recurrence, a month calendar with a print view, and automatic work orders. Meter-based plans open work orders from readings, handle counter rollover, and respect open linked occurrences.
- **Admin screens.** In-app user and role management, temporary password resets with a forced change at next sign-in, profile password and API key controls, and a filterable audit log.
- **Email notifications.** Rules by role, user or event, per-user opt-out for non-mandatory types, a delivery log with replay, and a test send. Nothing is sent until an admin adds a rule, and demo mode never sends.
- **Integrations and locations.** In-app webhook setup, delivery replay and integration health, a Settings area editor, and equipment site and area assignments.
- **Windows installer (beta).** An unsigned per-user installer runs the app on loopback and stores the SQLite database and attachments in the user's local data directory. The launcher backs up the database before pending migrations.
- **Fictional demo and project site.** `python run.py --demo` seeds a throwaway sample plant. A landing page is published with GitHub Pages. An end-user guide is in the app and on the site.
- **Optional connectors.** A read-only Modbus TCP edge connector (alpha) and a read-only MCP bridge for MCP-compatible apps.
- **Migrations, roles and storage.** A `migrate` command, `web` and `worker` process roles, and local attachment storage.
- **Security and reading format.** Shared permission and scope checks on every API route, and readings that carry unit, quality and source.
- **Notifications part 2.** Chat channels for Slack, Microsoft Teams Workflows, Google Chat, and JSON webhooks, plus an in-app inbox and bell, daily digests, alerts for assigned work and due or overdue PM, and rule presets. Merged into main and scheduled to ship in the next release.
- **Work-order extensions.** Failure codes, failure records on work orders, MTBF and MTTR reporting, repeat-failure notices and a reliability digest section. Merged, ships in the next release.

### v0.7 and earlier

- **v0.7.** Equipment QR tags with 21-up A4 printing, phone readings, photos and sessions. Shift patterns, crews, rosters, an append-only shift log, and versioned handover with acknowledgement, return, printable reports and escalation. Site time zones and record approval followed in v0.7.1.
- **v0.6.** Production Compose, scoped authorisation, backup and restore, webhook delivery and container hardening.
- **Earlier.** A local FastAPI logbook with SQLite (PostgreSQL optional), work orders, time-series readings, ingest, export, audit and outbound webhooks, plus an offline single-file app in `standalone/`.

Details of each release are in the [changelog](../CHANGELOG.md) and on the [releases](https://github.com/rohitdev14/Logentra-OS/releases) page.

## Next

These are the next steps, in planned order. Dates and scope can change.

1. **Spare parts.**
2. **Temporary-repair register.**
3. **Signed Windows installer.**
4. **Mobile app.** Installable from the browser, target Q1 2027.
