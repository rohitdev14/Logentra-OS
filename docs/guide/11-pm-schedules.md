# PM schedules

Use calendar plans to schedule recurring maintenance and open jobs on the work order board.

## Create a plan

1. Open `PM schedules` under Operations and select `New plan`.
2. Choose **Equipment** and enter a **Title**. In the fictional Northbrook Works demo, use P-101 and Monthly pump inspection.
3. Fill in `Instructions`, choose a **Priority**, and optionally select a **Template** and **Assignee**. The template name appears in the work order description.
4. Set `Interval count` and `Interval unit`. For a monthly inspection, enter 1 and select month.
5. Choose `Fixed` to keep the calendar schedule, or `Floating` to schedule the next job from the date the current one closes.
6. Enter the `Next due date` and `Lead days`. Lead days tell the app how early to open the work order. Leave `Active` selected and choose `Save plan`.

## Review the calendar and do the work

1. Use `Previous month` and `Next month` to browse dates. Select a plan title to open its details.
2. Check the `Due` and `Overdue` badges. The plan list shows when the lead window is open. The calendar marks an unfinished occurrence overdue after its local due date.
3. Select `Work order` on the calendar once the job exists, or find the job in **Work orders**. Follow the [work order steps](06-work-orders.md#move-or-close-a-job).
4. For a floating plan, move the job to **closed** to calculate the next due date. A fixed plan keeps its calendar dates.

## Change or pause a plan

1. Select the plan title and choose `Edit plan` to change the instructions, interval, or next due date.
2. Select `Deactivate` to pause future generation. Existing work orders stay on the board.
3. Select `Delete plan` when the plan is no longer needed. Close its current jobs before deleting it.

Supervisors and admins can manage plans. Technicians can view the plan list and calendar.

## Create a meter plan

1. Open `PM schedules`, select `New plan`, then choose `Meter` under `Trigger`.
2. Choose P-101 under **Equipment** and enter a **Title**. Choose Run hours under `Meter parameter`.
3. Enter 250 under `Meter interval` and enter the first threshold under `Next due reading`.
4. Enter 40 under `Meter lead` to let the work order open up to 40 hours before the threshold. Use `Rollover value` only when the counter wraps at a known value.
5. Select `Save plan`. The plan list shows the latest reading and the next due reading in hours.

When a reading reaches the lead window, a work order appears on the board and its occurrence appears on the calendar. While that order is pending, new readings update the meter without opening another order. Move the job to **closed** on **Work orders** to set the next threshold from the latest reading.

### Email notices

With a matching [notification rule](12-notifications.md), PM due can email eligible recipients when a calendar or meter work order opens. A plan assignee can also receive the work-order assignment email. PM overdue can email once per calendar occurrence once its local due date passes while the work order is still open. An upgrade records existing overdue occurrences without sending overdue email for them.

Select `Print` to print the displayed calendar month.

[Back to the guide](README.md)
