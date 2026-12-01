# Shift log and handover

Set up a roster, log your shift and pass work to the incoming lead.

## Who this is for

A supervisor or admin sets up the roster. An operator can add shift entries. In users mode, a rostered lead needs `handover.act`. A user with `shifts.manage` can also act on handovers. Only the incoming lead can use **Return handover** in users mode. In open mode anyone can act.

## Before you start

Create a site and set its time zone. For users mode, create accounts for your crews. Each rostered shift gets a handover automatically. With no current roster, **Shift log** shows **No shift scheduled now**.

## Steps

### Part A — Set up the roster

1. Open **Shifts & rosters**.
2. Choose the **Site**.
3. Open **Shift pattern**.
4. In **Add shift pattern**, fill **Pattern name** and **IANA timezone**.
5. Select **Create pattern**.
6. In **Shift definitions**, enter **Code**, **Shift name**, **Start time** and **Duration in minutes**.
7. Select **Add shift** for each slot. Use **Edit pattern** or the row's **Edit** action to change it.

![Two shift definitions in the fictional training pattern.](images/05-pattern.png)

1. Open **Crews**.
2. In **Add crew**, enter **Crew name**.
3. Select **Create crew**.
4. In **Crew members**, choose a **Crew** and a **User**.
5. Tick **Shift lead** for the lead.
6. Select **Save crew member**. Add other members the same way. Use **Rename crew**, **Edit** or **Remove** as needed.

![A roster crew in open mode, where members are optional.](images/05-crews.png)

1. Open **Roster**.
2. In **Assign crew**, choose **Date**, **Shift**, **Area** and **Crew**. Use **Whole site** for equipment with no assigned area, or use the area that matches the equipment.
3. Leave **Lead override** on **Crew lead** or choose a different account.
4. Select **Save roster entry**. Save the following shift too so it can receive the handover.
5. Set **From** and **To** in **Roster grid**, then choose **Show roster**. Use **Edit** on a row to correct it.
6. To copy assignments, use **Repeat pattern**. Set **First source date**, **Last source date**, **Area**, **Interval in days** and **Repetitions**, then select **Repeat roster**.

![The roster and Assign crew form with Whole site selected.](images/05-roster-assign-crew.png)

### Part B — Log and sign off as the outgoing lead

1. Open **Shift log** to see **Shift log and handover**.
2. Check **Outgoing**, **Incoming** and **Handover due**. Select the right **Shift** if the picker appears.
3. In **Add log entry**, fill **Title** and **Shift entry**. In open mode, enter **Your name**.
4. Pick a **Category**.
5. Set **Severity** to info, low, medium, high or critical.
6. Tick **Add to handover** for an entry the next crew needs.
7. Choose any supporting files in **Attachments**.
8. Select **Add entry**.

![The shift log composer with an entry flagged for the handover.](images/05-shift-entry.png)

1. Check **Shift timeline**. Use **All**, **In handover**, a category, **Readings**, **Work orders** or **Notes** to filter, and **Show revisions** to see edits.
2. On an entry, use **Add to handover**, **Comment** or **Attach** as needed. Use **Amend** followed by **Save amendment** for a correction, or **Void** with a reason to withdraw it.
3. In **Sign off handover**, check the **Draft**. Review **In handover** groups such as **Safety**, **Out of range**, **Work orders**, **Punch items**, **Log entries** and **Notes**. Use **×** to remove an item.
4. Fill **Outgoing summary**.
5. Use **Add note** for another point or **Save draft** to come back later.
6. Select **Sign off and hand over**. In open mode, check **Your name** in the sign-off form.

![The outgoing lead's sign-off panel with draft items.](images/05-sign-off.png)

### Part C — Review as the incoming lead

1. Open **Handover**.
2. Select **Open handover** for the shift. **Handover review** shows **Waiting for you** or **Awaiting acknowledgement** and can show the deadline and escalation role.
3. Read **Outgoing summary** and **Handover items**. Use **All**, **Not seen** and **Questions** to filter.
4. Select **Mark seen** on each item you review.
5. Use **Ask a question** if you need details. The outgoing lead can use **Answer**.
6. In **Acknowledge handover**, enter **Comment (optional)** if needed. Fill **Your name** in open mode.
7. Select **Acknowledge**. The handover records any items still unseen.

![The handover review, seen count and acknowledgement form.](images/05-handover-review.png)

If it needs correction, fill **Return to outgoing lead · reason required** and select **Return handover** instead. This opens a new draft for the outgoing lead to update and sign off again.

![The incoming lead's return form with a reason.](images/05-return.png)

### Part D — Set reminders and categories

1. Open **Shifts & rosters**.
2. Choose the **Site**.
3. Open **Handover & escalation**.
4. Set **Acknowledge within (minutes)**.
5. Set **Out-of-range reading lookback (days)**.
6. Choose **First escalation role**.
7. Set **Sign-off reminder before shift end (minutes)**.
8. Select **Save settings**.

![Site-level reminder and escalation settings.](images/05-escalation.png)

1. Open **Log categories**.
2. Use **Edit** for an existing category or **Add category** for a new one.
3. Enter **Category name** and **Sort order**.
4. Set **Active**.
5. Select **Create category** for a new category, or **Save** for an edit.

![The log category list and add-category form.](images/05-categories.png)

### Look up an earlier shift

1. On **Shift log**, select **Shift log history**.
2. Use **From**, **To**, **Area**, **Crew**, **Category**, **Severity** and **Equipment** to narrow the list.
3. On **Handover**, open an earlier handover or choose **Export CSV**.
4. In a handover, use **Audit trail**, **Versions** and **Print / PDF**.

![Handover history with the completed training shift.](images/05-handover-history.png)

### Try it in the demo

1. Start `python run.py --demo` and open **Shifts & rosters**.
2. Choose Northbrook Works in **Site**.
3. On **Shift pattern**, create a pattern using **Add shift pattern**. Set **Pattern name** to Training and **IANA timezone** to UTC, then select **Create pattern**.
4. Note the current UTC date and time. In **Shift definitions**, set **Code** to A, **Shift name** to Outgoing, **Start time** to two minutes before now, and **Duration in minutes** to 30. Select **Add shift**. Add a second shift with **Code** B and **Shift name** Incoming. Set its **Start time** to exactly 30 minutes after Outgoing starts and its **Duration in minutes** to 30. Write down each start date in UTC. The dates can differ at midnight.
5. On **Crews**, enter Training crew in **Crew name** and select **Create crew**. Skip **Crew members** in open mode.
6. On **Roster**, save one **Assign crew** entry for each shift using its UTC start **Date**, **Area** set to **Whole site**, and Training crew as **Crew**. Select **Save roster entry** each time.
7. Open **Shift log**. Add an entry about P-101 using **Your name**, **Title** and **Shift entry**. Tick **Add to handover** and select **Add entry**.
8. Fill **Outgoing summary** and use **Sign off and hand over**. Open the review if needed, use **Mark seen** for the included items and select **Acknowledge**. You can do this as soon as you sign off.

## What happens next

The handover goes from **Draft** to **Signed off** to **Acknowledged**. Sign-off saves the included items and summary as a snapshot with a SHA-256 hash.

The app adds unannotated out-of-range readings within the lookback, open high or urgent work orders, and open punch items when they match both the site and area. Such items carry an auto tag.

The background job runs with server role `all` or `worker`. It sends a sign-off reminder and escalates overdue acknowledgements. With no incoming shift, escalation happens at sign-off. Notices appear in the **Handover** menu count and as webhook events.

## Common mistakes

- **No shift scheduled now** means you need a current roster entry. Check the time zone, date and shift start.
- Avoid assigning an area when the equipment has no area. Use **Whole site** so its readings and tasks can match.
- Open-mode crews can work without members. In users mode, assign the right crew lead or **Lead override** before working the shift.

## Not in the app yet

- The demo starts without shift patterns, crews or roster entries. Add them with the exercise above.
- Handovers open from the roster. There is no manual new-handover action.
- Email and chat notifications are on the roadmap. Use the **Handover** menu count for in-app notices. The server **Dashboard** does not show the handover notices panel.
- **Coming later** lists a second escalation level, overdue sign-off escalation and per-area timer overrides.

Next: [Work orders](06-work-orders.md) · [Back to the guide](README.md)
