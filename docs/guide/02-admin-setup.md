# Admin setup

Set up your sites, people and equipment in the order you will need them.

## Who this is for

An admin can do these steps. A supervisor can set up shifts, equipment and templates. A custom role needs the permission for each task.

## Before you start

Have your site names, time zones, equipment tags and user list ready. **Sites** needs `users.manage`. Opening **Settings** also needs `settings.manage`.

## Steps

### Create a site

1. Open **Settings**.
2. In **Sites**, pick **New site** in **Site**.
3. Enter **Site name**.
4. Enter an **IANA timezone**, such as `Asia/Singapore`.
5. Select **Create site**. When editing an existing site, select **Save site**.

![The Sites card with the time zone field.](images/02-sites.png)

If there is no site, **Shifts & rosters** also offers **Create a site**.

### Add an area

1. Open **Shifts & rosters**.
2. Choose your **Site**.
3. Open **Roster**.
4. Select **Add area**.
5. Enter **Area name**.
6. Select **Save**.

![Adding a roster area.](images/02-add-area.png)

### Set up equipment

1. Open **Equipment**.
2. Select **Columns…** to open **Equipment columns**.
3. Select **Add column** for any extra field you need.
4. Select **Done**.
5. Select **Add row**.
6. Fill the tag and other cells. Each cell saves as you leave it.
7. Use **Logs params** to [set reading parameters and limits](03-readings-and-logs.md#set-parameters-and-limits).

![The equipment table with fictional tags.](images/02-equipment.png)

Use **Search** and **Category** to narrow the table. **Import table** opens bulk import. **Export CSV** and **Export Excel** copy the table out. **Delete** removes a row. **QR tags** opens **Print QR tags**.

### Add users and roles

1. Open **Users & roles** to see **Users and roles**.
2. Select **Add user**.
3. Enter **Username** and **Display name**.
4. Set a **Password** of at least eight characters.
5. Choose a **Role**.
6. Select **Create user**.

![The Users and roles page and its add-user form.](images/02-users.png)

| Role | What you use it for |
| --- | --- |
| **admin** | Manage the whole installation. |
| **supervisor** | Manage equipment, templates, work assignment and closure, approvals, audit, webhooks and shifts. |
| **technician** | Log readings and shifts, add notes, fill records, report work, submit documents and act on handovers when rostered. |
| **viewer** | Read site data without making changes. |
| **ingest** | Send readings from an edge connector. |

For a custom role, use **Custom role**, fill **Name**, tick the permissions and select **Create role**. See the [permission table](../v0.7/permissions.md).

Use **API key**, **Read-only key** or **Phone sessions** for the selected user. **Delete** removes a user. Crew lead or **Lead override** is a roster assignment. A person assigned to lead needs `handover.act`, which the technician role includes.

### Add templates and starter packs

1. Open **Templates** to see **Record templates**. Follow [Make a template](07-records-and-punch-list.md#make-a-template) to build one.
2. For optional sample templates and columns, open **Backup** to see **Backup & starter packs**.
3. In **Optional starter packs**, select **Add this pack** for the pack you want.

### Set the QR address

1. Open **Settings**.
2. Find **QR server address**.
3. Enter the phone-reachable HTTPS address in **Public server URL**.
4. Select **Save address**.

## What happens next

You can add [reading parameters](03-readings-and-logs.md), [print tags](04-qr-tags-and-phone-entry.md) and [roster crews](05-shift-log-and-handover.md).

## Common mistakes

- Set the site time zone before collecting readings or scheduling shifts.
- In open mode everyone has full access, including to settings and data. Users mode uses the selected role and permissions.
- When your equipment has no area, choose **Whole site** in the roster for handover matching.

## Not in the app yet

- **Settings** has no area editor. Use **Shifts & rosters**, **Roster**, then **Add area**. This action needs `users.manage`.
- Equipment site and area assignment use the equipment API or sync with `site_id` and `area_id`.
- User role and scope edits, deactivation, password reset, your own password change and key listing or revocation have no screen. The API provides user updates, password change and key management.

Next: [Readings and logs](03-readings-and-logs.md) · [Back to the guide](README.md)
