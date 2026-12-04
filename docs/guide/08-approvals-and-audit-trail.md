# Approvals and audit trail

Send a document for review, review assigned submissions and find the history of a decision.

## Who this is for

Technicians can submit documents. Supervisors and admins can approve records and may review documents if the route assigns them. Managing routes needs `routes.manage`.

## Before you start

There are two approval flows. Use **Approval** on a record for checklist results. Use **Approvals** for files routed as documents.

## Steps

### Submit a document

1. Open **Approvals**.
2. Select **Submit for approval**.
3. Enter **Title**.
4. Enter **Document type**, such as `commissioning_test_sheet`.
5. Use **Link to equipment** if the file relates to a tag.
6. Enter a **Work order id** if relevant.
7. Choose a **Routing rule**, or keep **Auto-match by type / site**.
8. Select **choose file** to pick the file.
9. Select **Submit for approval**. The first approver gets the document in the in-app queue.

![The document approvals queue and document list.](images/08-approvals.png)

### Review and revise a document

1. Open **Approvals**.
2. In **Waiting on you**, choose **Review**. To look up another document, use **Search**, **Status** and **Open** in **All documents**.
3. Check the stepper and use **Preview** or **Download**.
4. Add a message in **Comment thread** with **Comment** if needed.
5. Select **Approve**, **Return for changes** or **Reject**. Add a comment before returning or rejecting.
6. For a returned document, use **choose file** on its detail page for a new revision, then select **Submit for approval**. The route starts again.

![A document with its approval steps, revision and comment controls.](images/08-document.png)

### Set up an approval route

1. Open **Approval routes**. **Routing rules** in **Approvals** also goes there when available.
2. Select **New route**.
3. Enter **Name** and, if useful, **Description**.
4. Set **Document type filter (optional)** if the route is for one type.
5. Enter one step per line, such as `role,supervisor,Supervisor` for a role or `user,usr_example,Review lead` for a user ID.
6. Tick **Enabled** when the route is ready.
7. Select **Save**. Use **Edit** or **Delete** on the route list as needed. The most specific enabled matching route wins.

![The approval route setup and its first step.](images/08-routes.png)

### Look up activity

1. On a record, open **Audit trail**.
2. On a handover, check **Audit trail** and **Versions**.
3. On a document, read **Comment thread**.
4. In **Shift log**, turn on **Show revisions** to check changes and void reasons, or open **Shift log history** to find past entries.

### Review the global audit log

1. Open **Audit log** in the **Admin** navigation with an account that has `audit.read`, such as an admin or supervisor. This permission grants access to the installation-wide audit log, including for accounts with a site or area assignment.
2. Enter any combination of **Actor**, **Action**, **Entity type**, **Entity ID**, **From date (UTC)** and **To date (UTC)**. Select **Apply filters**.
3. Review the matching rows and use **Previous** or **Next** to move through the results.

The API endpoint `GET /api/audit` supports exact matches on `actor`, `action`, `entity_type` and `entity_id`. The `since` and `until` filters accept inclusive UTC dates in `YYYY-MM-DD` format. Use `page` and `page_size` for paged results or omit `page` to get the existing list response with `limit`.

## What happens next

The next route step appears for its assigned approver. An approved document locks. A rejected document cannot be resubmitted. [Record approval](07-records-and-punch-list.md#submit-and-review-a-record) happens on the record page and needs `records.approve`.

## Common mistakes

- Check the assigned route and status before asking someone to review.
- Use the in-app queue to check assignments.
- When returning or rejecting, enter the reason before choosing the action.

## Not in the app yet

- Site filters for approval routes use the API. The route editor has a document type filter.
- **Work order id** accepts free text. Check the ID in **Work orders** before submitting.
- Approval uses in-app queues and supports [email notifications](12-notifications.md) through configured rules. Chat notifications are planned.

Next: [Documents and attachments](09-documents-and-attachments.md) · [Back to the guide](README.md)
