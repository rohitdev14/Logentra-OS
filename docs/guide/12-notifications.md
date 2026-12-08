# Notifications

## Who this is for

Admins can set up email channels. Admins and supervisors can manage rules and review deliveries. Signed-in users can set their own preferences.

## Before you start

Have the SMTP settings for your relay and add recipient emails in **Users & roles**. New installations start without notification rules.

## Steps

### Set up an email channel

1. Open **Notifications** in the **Admin** navigation and select **Channels**.
2. Select **Add channel** and choose **Email**.
3. Enter the SMTP host, port, TLS mode, From address and any credentials your relay requires. Use STARTTLS or SSL when your relay supports it. SMTP authentication with TLS set to `none` sends the password in clear text.
4. Select **Create channel**, then use **Send test**. Enter a test recipient or leave it blank to use the email on your account.

Channel settings require installation-wide `settings.manage` access. The stored SMTP password is write-only and is not encrypted at rest. Set `LOGENTRA_SMTP_PASSWORD` to supply the password from the server environment. `LOGBOOK_SMTP_PASSWORD` is the fallback name. An environment password takes precedence over the stored value. The app shows **Managed by config** when an environment password is active.

### Choose who receives notifications

1. In **Notifications**, select **Rules**, then **Add rule**.
2. Choose a notification type and a channel.
3. Set the audience to a role, a user, or a dynamic target such as the work-order assignee or record submitter.
4. Choose a site and area for the rule if needed. Each recipient must have access to the event’s location and permission to read it.
5. Leave the throttle blank to use the type default. Out-of-range readings are grouped by equipment and parameter for 60 minutes by default.

Rules and delivery history require installation-wide `webhooks.manage` access. Enter the recipient’s email in **Users & roles**. A missing or invalid email produces a **skipped** delivery with a reason. Set the QR server address in **Settings** to include links back to the app. A notification link can open the matching view after sign-in if you have permission to use it.

### Assignment and PM email

A Work order assigned rule can email the new assignee. People who assign an order to themselves do not receive that assignment email. PM due applies when a work order is created for a calendar or meter occurrence. PM overdue applies once per calendar occurrence after the site-local due date, while the work order remains open. An upgrade records existing overdue occurrences without sending overdue email for them. These notices link to the Work orders view.

### Set your preferences

Open **Profile** and find **My notifications**. Select the notification types you want to opt out of and choose **Save preferences**. Handover escalation emails apply when a matching rule exists and you qualify as a recipient.

### Check delivery history

Open **Delivery log** to filter by notification type, state, channel or user. Temporary connection and SMTP errors can be retried automatically. Dead deliveries with an enabled channel can be replayed up to three times. Enter a reason when you choose **Replay**.

## What happens next

Logentra OS queues a message after a matching reading, work order, approval or handover event is saved. The worker removes delivered rows after 30 days and dead or skipped rows after 90 days.

## Common mistakes

- Demo mode never queues or sends email, including test sends.
- If a user receives no email, check their account email, location, role and preference for that notification type.

Next: [Glossary](glossary.md) · [Back to the guide](README.md)
