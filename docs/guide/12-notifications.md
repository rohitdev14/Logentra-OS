# Notifications

## Who this is for

Admins can set up email and chat channels. Admins and supervisors can manage rules and review deliveries. Signed-in users can set their own preferences.

## Before you start

For email, have the SMTP settings for your relay and add recipient emails in **Users & roles**. For chat, have an HTTPS webhook for the room. New installations start without notification rules.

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

### Read notifications in the app

Choose the In-app inbox channel in a rule to deliver notifications inside the app. The inbox uses the same audience, permissions, location, throttle and preferences as email rules. A recipient can use the inbox without an email address.

After signing in, open the notification bell for the latest items and their unread count. Choose **Open inbox** for the full list. Filter by Unread, All or notification type. You can **Mark read**, **Mark unread**, **Mark all read** or **Archive** items. Opening a linked item marks it read and takes you to the matching view if you still have access.

Inbox cleanup removes archived items, read items older than 30 days, and any item older than 90 days. Each user keeps up to 500 recent items.

### Post to a chat room

In **Notifications**, open **Channels**, choose **Add channel**, select a provider, and enter the address. **Send test** posts one sample to the room. The channel list and delivery log show the destination hostname.

- Slack. Create an incoming webhook for the room and paste its address into `Webhook URL`. The address has the form `https://hooks.slack.com/services/<your-webhook-path>`.
- Microsoft Teams. Create a workflow using `When a Teams webhook request is received`, then configure it to post an Adaptive Card to the room. Paste the workflow URL into `Webhook URL`. Office 365 connector webhooks are retired.
- Google Chat. Add an incoming webhook to the space and paste its address, including the provider's query parameters, into `Webhook URL`.
- JSON webhook. Enter an HTTPS endpoint such as `https://relay.northbrook.example/<your-webhook-path>`. The request includes a delivery ID in the JSON and in `X-Logentra-Delivery-ID`. Receivers can use that ID to deduplicate retries. If you set a signing key, verify the HMAC-SHA256 in `X-Logentra-Signature` against the original request bytes.

Create a rule for the channel and select **Chat room** as its audience. Each matching rule produces one delivery. Everyone in the room can read what the rule sends. The message includes the title, declared facts, severity and a link when a public app address is configured. The rule's site and area are the only location checks. An unscoped rule receives matching events even if their site or area is missing. A site-scoped rule requires that exact site, and an area-scoped rule requires that exact area. Only users with installation-wide `webhooks.manage` can manage these rules.

Chat delivery is at least once, so retries can produce duplicate posts. Temporary connection failures and provider statuses 408, 425, 429 and 5xx retry with backoff. The worker sends at most once per second to each room channel. After correcting a failed configuration, use **Replay** in the **Delivery log**.

Webhook URLs and signing keys are write-only. Stored values are unencrypted in the database, like SMTP passwords. For production, supply the value in the server environment and set the channel’s `Secret environment variable` to a name such as `LOGENTRA_NOTIFY_NORTHBROOK_ROOM`. For the JSON webhook, that variable supplies the signing key and the endpoint stays in the channel configuration.

Chat sends require HTTPS and verify the server certificate on every connection. The operator can set `LOGENTRA_NOTIFY_ALLOWED_HOSTS` to a comma-separated list of exact hostnames, for example `relay.northbrook.example`. Only a listed host may use a private address or a port other than 443. To trust a plant LAN CA, set `LOGENTRA_NOTIFY_CA_BUNDLE` to the CA’s PEM file. Certificate verification cannot be turned off.

### Daily digest

To group updates into one daily delivery, set a rule's **Mode** to **In the daily digest**. It can deliver by email, inbox or chat. Required notifications still go immediately. Open **Profile** and select **Include in my daily digest** to group optional types for your own email and inbox channels. Opting out takes precedence.

Admins set **Digest time** on the **Channels** tab. The default is 07:00 in the recipient's site time zone, or the rule's site time zone for a chat room. Recipients without a site use the installation time zone. Time changes apply to newly held updates. A scheduled update keeps its slot. If a digest already went out that day, the worker includes later updates in the next day’s digest.

The worker sends digests only while the server runs. If it was off at digest time, it groups missed updates into one catch-up digest when it starts. Digests use at-least-once delivery, so retries can produce duplicates. The **Delivery log** shows held updates as `held` and compiled updates as `digested`.

A digest can include your assigned open work orders and the calendar PM plans due this week or overdue. Reliability this week shows failures and downtime since Monday at midnight when there is activity. Sections use the user's permissions and location, or the room rule's location. Choose the Daily summary notification type (`digest.daily`) to receive snapshots on days without updates. A digest with no updates or snapshot lines is skipped.

A site- or area-scoped user can see an inbox item only when its location matches their scope. This also applies when a location-bound update, such as a work order with no assigned site, has a missing location.

### Start from a preset

Open **Notifications** and select **Presets** to start with Inbox basics, Maintenance email, Daily summary, Plant chat room, or Repeat failures to supervisors. Pick an existing channel for each requested slot and optionally choose a site and area. A preset creates ordinary rules using those choices. It never creates channels or credentials. Presets that use a digest follow the installation’s digest time, 07:00 in the site time zone by default.

Select **Preview** to see which rules would be created or skipped and why. Select **Apply** to create the rules. Equivalent rules already in the system are skipped. Find the rules on the **Rules** tab with a **From preset** label and edit them as usual.

Select **Remove** on the preset card and confirm to delete the rules still tagged with that preset, including ones you edited. Manually created rules stay in place.

### Set your preferences

Open **Profile** and find **My notifications**. Select the notification types you want to opt out of and choose **Save preferences**. Handover escalation emails apply when a matching rule exists and you qualify as a recipient.

### Check delivery history

Open **Delivery log** to filter by notification type, state, channel or user. Temporary connection and SMTP errors can be retried automatically. Dead deliveries with an enabled channel can be replayed up to three times. Enter a reason when you choose **Replay**.

## What happens next

Logentra OS queues a message after a matching reading, work order, approval or handover event is saved. The worker removes delivered rows after 30 days and dead or skipped rows after 90 days.

## Common mistakes

- Demo mode never queues or sends notifications, including test sends.
- If a user receives no email, check their account email, location, role and preference for that notification type.

Next: [Glossary](glossary.md) · [Back to the guide](README.md)
