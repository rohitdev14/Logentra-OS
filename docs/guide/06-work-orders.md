# Work orders

Report a job, track its status and close it when the work is complete.

## Who this is for

A technician can report work. A supervisor or admin can assign and close it. Custom roles need the matching permissions.


## Before you start

Know the equipment tag, the problem and how urgent it is. On **Work orders**, use **Search** or **Priority** to find a job before creating another.

## Steps

### Report a job

1. Open **Work orders**.
2. Select **+ New work order**.
3. Enter **Title** and **Description** on **New work order**.
4. Choose **Priority** from low, medium, high or urgent.
5. Choose **Due**, **Equipment** and **Assignee** as needed and if available.
6. Select **Create work order**.

![The work order board with its status columns.](images/06-board.png)

![The new work order form.](images/06-new-work-order.png)

### Update a job

1. Open the job from **Open**, **In progress**, **On hold** or **Done**.
2. Update **Status**, **Priority**, **Due**, **Equipment**, **Assignee** or **Description** as needed.
3. Select **Save changes**.
4. Under **Comments**, write an update and select **Add comment**.
5. In **Labour / time**, fill **Minutes** and **Note**, then select **Add time**.
6. In **Attachments**, enter **Filename (metadata)** and select **Add attachment metadata** to note an external file name.

![A work order with status, comments and labour fields.](images/06-detail.png)

### Move or close a job

| Current status | Allowed next status |
| --- | --- |
| **open** | **in progress**, **on hold**, **done** |
| **in progress** | **on hold**, **done**, **open** |
| **on hold** | **in progress**, **open** |
| **done** | **closed**, **in progress** |
| **closed** | Final |

1. Choose the permitted **Status**.
2. Select **Save changes**. Moving to **closed** needs `workorders.close`.

### Work type

Work orders can be corrective, preventive, inspection, or improvement. PM jobs create preventive orders. Use the **Type** filter on the work-order board to show one type. In the app, users with installation-wide assignment access can select a type when creating or editing an order. A module enabled by your administrator may ask for more information before you can complete an order.

## What happens next

Closed jobs stay in the **Done** column. Jobs from [PM schedules](11-pm-schedules.md) appear on the same board. Closing a floating PM job sets the next due date. A job can also come from the phone's **Raise work order** action, an enabled [automatic rule](03-readings-and-logs.md#set-an-automatic-work-order-rule) or the API.

## Common mistakes

- Use **done** before closing a job.
- Check **Priority** before saving. Matching open high or urgent jobs can appear in the shift handover.
- Ask a supervisor to assign or close a job if your role lacks access.

## Not in the app yet

**Add attachment metadata** saves the filename. The work order page has no file upload control. The API accepts work order files. For an approval document, use [document submission](08-approvals-and-audit-trail.md#submit-a-document) with the work order ID.

Next: [Records and punch list](07-records-and-punch-list.md) · [Back to the guide](README.md)
