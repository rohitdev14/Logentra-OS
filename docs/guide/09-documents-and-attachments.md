# Documents and attachments

Choose where to put a file so the next person can find it.

## Who this is for

Operators can add evidence to the workflows they can edit. Admins can see storage totals and manage backups.

## Before you start

For document revisions and shift attachments, the default file limit is 25 MiB per upload. The default allowed extensions are PDF, PNG, JPG, JPEG, GIF, WebP, TXT, CSV, XLSX and DOCX. The server checks the file contents too. Your admin can configure the limit and allowed extensions.

Phone entries allow up to three photos. The browser converts selected images to JPEG before upload. The server accepts JPEG, PNG and WebP for reading photos, with a default limit of 2 MiB per photo.

## Steps

### Store a document revision

1. Open **Approvals**.
2. Use **Submit for approval** and select the file. See [Submit a document](08-approvals-and-audit-trail.md#submit-a-document).
3. For a returned submission, add a new revision on the document page.
4. Open **Preview** or **Download** to retrieve a revision you can access.

### Attach evidence to a shift or reading

1. Use **Attachments** in **Add log entry** when creating a shift entry.
2. Select **Attach** on an existing shift entry to add files later.
3. Use **Add photo (0 of 3)** on the [phone form](04-qr-tags-and-phone-entry.md#enter-readings-on-a-phone) for reading photos.
4. Open **Log book** to find the photos in the reading history.

### Check where files are stored

1. Open **Backup** to see **Backup & starter packs**.
2. Find **Attachment storage** to see storage used by reading photos, shift files and document revisions.

![Attachment storage totals on Backup and starter packs.](images/09-storage.png)

## What happens next

The server keeps uploaded files in its attachment storage. Keep that storage with the database in a [server backup](../v0.7/OPERATIONS.md).

## Common mistakes

- Renaming a file's extension does not change its contents. Export it in a supported format.
- Check the upload limit and your access if attaching a file fails.
- Use **Preview** for supported browser previews and **Download** for other file types.

## Not in the app yet

A work order's **Attachments** section stores a filename through **Add attachment metadata**. Use the work order API for a direct work order file upload, or put the file in the document, shift or reading workflow it belongs to.

Next: [Exports, API and connectors](10-exports-api-and-connectors.md) · [Back to the guide](README.md)
