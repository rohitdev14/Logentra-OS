# Failure codes and reliability

## Who this is for

Administrators can manage the installation-wide failure-code library. Supervisors and technicians can read it and open Reliability from Operations.

## Before you start

Problem describes what was observed. Cause describes why it happened. Remedy describes what was done. Problem is marked required by default. Each dimension has its own list and code names are unique within that list.

## Steps

### Load the starter set

Open Failure codes in Admin and select **Load starter codes**. The result shows how many codes were created and skipped. Existing codes keep their labels and active status.

### Organise a list

1. Choose a dimension.
2. Select **Add code** and enter a code and label. A code becomes a group when you add a child and choose it as the **Parent group**. Groups contain one level of child codes.
3. Enter an **Equipment category** if the code only applies to that category. Leave it blank for every category. The **Category filter** includes codes for the selected category and codes with no category.
4. Use **Edit dimension** to rename the list or change its **Required** setting.

### Edit or deactivate a code

Select **Edit** to change a label, category, parent, or sort order. Select **Deactivate** to keep a code in the library while making it unavailable for selection.

### Record failure details on a work order

Open the **Failure** tab on a corrective work order linked to equipment. Answer **Did the equipment stop or lose its function?** and, if you answer Yes, choose up to one code in each list. Enter failure and restoration times in UTC if they differ from the work-order times. A blank failure time uses the order’s creation time. A blank restoration time uses completion once the order is done or closed. The default restoration time clears when you reopen the order and follows its next completion. Add a note if needed and select **Save failure details**.

### Configure close-out

In Admin, open Failure codes and find **Close-out**. Leave **Require failure details** Off to make the Failure tab optional. We recommend **At completion** when your team is ready to require an answer. At closure applies the check when someone closes the order instead. A Yes answer also needs a code in each active required list. Set **Tracking start (UTC)** to record when the installation began collecting failure details.

### Read the Summary

Open **Reliability** in Operations. Choose a **Period** and use the site, area, category or equipment filters. Use **Group by** to compare equipment, categories, areas, sites or months. Choose an **Equipment filter** to see the failure events and monthly results for one asset.

The window uses calendar hours and the equipment site’s time zone. It starts on the latest of the selected start date, tracking start, and equipment creation date. It ends at the close of the selected period or now, whichever comes first. Moving tracking start forward excludes earlier time and failures. Downtime merges overlapping outages and includes open outages through the window end. Operating time is the window minus downtime. MTBF divides operating time by the failure count. MTTR averages the full time from failure to restoration for restored failures. This can include waiting when the failure time defaults to work-order creation. Availability divides operating time by the window. Groups pool hours and counts.

A low sample means fewer than three failures for MTBF or fewer than three restored failures for MTTR. Counts remain visible. Unanswered counts completed or closed corrective orders with equipment and no Yes or No answer. Uncoded counts failures missing a required code. Invalid counts records with restoration earlier than failure. Unlinked counts corrective orders without equipment.

### Read the Pareto

Choose a **Dimension** and use **Rank by** to sort codes by count or downtime. Uncoded shows failures without a code in the selected dimension. Pareto downtime sums individual outages, so its total can exceed merged downtime in Summary.

### Export CSV files

Use **Export CSV (metrics)** for the selected grouping or **Export CSV (failures)** for the matching events and codes. The failures export includes UTC and site-local times. The screen reports when the file reaches the 50,000-row export cap.

### Set up repeat-failure notices

In Admin, open Failure codes and find **Close-out**. Set **Repeat failure count** and **Repeat failure window (days)**. The defaults are three failures on the same equipment in 30 days. A notice is triggered when a record reaches the threshold. Only corrective failure records linked to equipment count.

To send notices to supervisor inboxes, open Notifications, select Presets, and apply Repeat failures to supervisors. You can also add a Repeat failures rule directly. Nothing sends until a matching rule exists. Demo mode never sends.

### Read reliability in the daily digest

Reliability this week shows the failure count and downtime from Monday at midnight to the time the daily digest runs. The week follows the recipient's site time zone, and room digests follow the room rule's location. The section is omitted when there are no failures or downtime.

## What happens next

Active codes without children are selectable while their parent, if any, is active. The demo includes the starter library.

## Common mistakes

- Code names and their dimensions are fixed after creation.
- Move or delete a group's children before deleting the group.

Next: [Glossary](glossary.md) · [Back to the guide](README.md)
