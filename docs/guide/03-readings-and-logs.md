# Readings and logs

Set limits, enter readings and explain values that fall outside the limits.

## Who this is for

Operators with the technician role can log readings and annotate points. Supervisors and admins can configure equipment and work order rules. In open mode, you can do all the steps.

## Before you start

Know the equipment tag, the units and the limits for each reading. Open **Logs** to reach **Log book**.

## Steps

### Set parameters and limits

1. In **Equipment**, choose **Logs params** for the row. You can also select **Edit parameters / limits** on **Log book**.
2. Select **Add parameter**.
3. Enter **Key**, **Label** and **Unit**.
4. Set **Min** and **Max** if you use limits. A blank bound leaves that side open.
5. Select **Save**.

![The log parameters dialog for P-101.](images/03-parameters.png)

Use **Remove** to delete a parameter. **Save as defaults for Pump** stores the setup for the Pump category. **Load Pump defaults** copies saved settings to the item you are editing when that preset exists. **Cancel** closes the dialog.

### Enter a reading

1. Choose the tag in **Equipment** on **Log book**.
2. Check **Date** and **Time** in **New entry**.
3. Fill **Entered by** when applicable.
4. Enter values in the parameter fields. The fields show the bounds.
5. Enter **Remarks** if needed.
6. Select **Save entry**.

![A new logbook entry for a pump reading.](images/03-entry.png)

Read **History** under the form. Values outside the limits appear in bold red. An asterisk shows a value has a note. Larger or access-scoped installations can show history in pages. Use **Print / PDF** to print or **View trends** to review a chart.

![A red value in the reading history.](images/03-history.png)

### Add a note in Trends

1. Open **Trends**.
2. Choose your equipment, parameter and date range.
3. Select a chart point.
4. Select **Add annotation** if the point has no note.
5. Enter **Cause** and **Action taken**.
6. Check **Initials / name** and **Timestamp**.
7. Select **Save**. When editing a note, **Delete note** removes it.

![The vibration chart with two points over the limit.](images/03-trends.png)

![The annotation form for a point on a trend.](images/03-annotation.png)

An out-of-range point without a note is unacknowledged. Use **Out-of-range alerts** and **Recent alerts** on **Dashboard** to find these points.

### Set an automatic work order rule

1. Open **Work orders**.
2. Select **Auto-create rules**. You need `workorders.assign`.
3. Choose **Equipment (blank = any)**.
4. Set **Parameter key (blank = any)**.
5. Choose **Priority**.
6. Enter **Cooldown (minutes)** and **Title template**.
7. Tick **Enable this rule** if you want the rule active.
8. Select **Add rule**.

![The rule form with equipment and parameter filters.](images/03-auto-rules.png)

Rules start off by default on a fresh installation. Use **Enable**, **Disable** or **Delete** on an existing rule.

### Import a table

1. Open **Import**.
2. Choose **Equipment rows**, **Log readings** or **Template items (rows of a record template)** in **What are you importing?**.
3. For readings, choose Long or Wide in **Log layout**. Long means one parameter value per row. Wide means one row with several parameter columns.
4. Select **Choose file** to load a CSV or XLSX file from your computer. **Blank import templates** provides examples.
5. Match the input columns in **Column mapping**.
6. Select **Import** when the preview looks right.
7. Use **Import another file** to repeat.

![Import preview with column mapping for a fictional tag.](images/03-import.png)

## What happens next

The browser reads the import file. Saved readings are available in **Log book** and **Trends**. A new out-of-range reading can create a task if it matches an enabled work order rule.

## Common mistakes

- Use the unit beside the parameter field.
- Check the time zone and entry time before saving.
- Add a note from **Trends** if you want to acknowledge a chart point. A general **Remarks** entry has a different purpose.

Next: [QR tags and phone entry](04-qr-tags-and-phone-entry.md) · [Back to the guide](README.md)
