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

1. Open **Settings** and select the site in the **Sites** card.
2. Under **Areas**, select **Add area**.
3. Enter an **Area name** and optional **Area code**, then select **Create area**.
4. Use **Edit area** to update the name or code. Use **Delete area** when the area is unused.

If an area is in use, the app identifies what still references it. Update the listed assignments before deleting the area. Adding or editing areas requires `users.manage`.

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

### Assign equipment to a site or area

1. In **Equipment**, select **Edit location** on an equipment row.
2. Choose a **Site**, then select an **Area** if the equipment belongs to one.
3. Select **Save location**. Choose **All sites** to clear the assignment, or **All areas** to keep only the site.

**Site** and **Area** are built into the equipment table. Changing a location requires installation-wide `equipment.write` access.

### Add users and roles

1. Open **Users & roles** and select **Add user**.
2. Enter **Username**, **Display name**, and an optional **Email**.
3. Enter a **Password** of at least eight characters and choose a **Role**.
4. Choose a **Site** and optionally an **Area**. Leave **Site** at **All sites** for an account that needs access across the installation.
5. Select **Create user**.

| Role | What you use it for |
| --- | --- |
| **admin** | Manage the whole installation. |
| **supervisor** | Manage equipment, templates, work assignment and closure, approvals, audit, webhooks and shifts. |
| **technician** | Log readings and shifts, add notes, fill records, report work, submit documents and act on handovers when rostered. |
| **viewer** | Read site data without making changes. |
| **ingest** | Send readings from an edge connector. |

Use **Add role** to name a custom role, select its permissions, and save it. **Edit role** lets you update or delete a custom role. Use **View role** to inspect a built-in role. See the [permission table](../v0.7/permissions.md).

### Edit access and reset a password

1. Filter **Users & roles** by name, role, site, area, or status to find the account.
2. Select **Edit user** to change its role, scope, display name, or email.
3. Clear **Active** and select **Save user** to deactivate the account. Set **Active** again to restore access. Keep an active user with **Users & roles** access.
4. Select **Reset password** if the user is locked out. Leave **Temporary password** blank to generate a password or enter one of at least eight characters.
5. Copy the temporary password before closing the dialog and share it privately. The reset signs the user out of existing sessions. At the next sign-in, the user must choose a new password and then sign in again.

Use **API keys** or **Phone sessions** on the account row to manage those credentials. Crew lead and **Lead override** are roster assignments. A person assigned to lead needs `handover.act`, which the technician role includes.

### Change your own password

Open **Profile**, enter your current password and your new password twice, then select **Change password**. This signs you out of all sessions. Sign in again with the new password.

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

Next: [Readings and logs](03-readings-and-logs.md) · [Back to the guide](README.md)
