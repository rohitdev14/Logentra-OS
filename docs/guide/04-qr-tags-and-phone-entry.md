# QR tags and phone entry

Print an equipment tag and use a phone to enter readings at the equipment.

## Who this is for

An admin or supervisor can prepare tag sheets. An operator with the technician role can log readings and report work from a phone.

## Before you start

Your phone must reach the server. Use a users-mode network server with the [HTTPS production profile](../v0.7/OPERATIONS.md) and a [configured QR address](02-admin-setup.md#set-the-qr-address). Set the equipment's reading parameters before printing.

## Steps

### Print tags

1. Open **Equipment**.
2. Select **QR tags** to open **Print QR tags**.
3. Use **Site**, **Area** and **Search** to find the equipment.
4. Tick the rows you want or use **Select visible**. **Clear selection** clears the ticks.
5. In **Label settings**, choose **Start at position** if you have a partly used sheet. The sheet is A4 with 21 labels of 63.5 × 38.1 mm each.
6. Check **Preview**.
7. Select **Print / Save as PDF**.
8. Print at 100% scale.

![Selected equipment and the label sheet preview.](images/04-print-tags.png)

### Enter readings on a phone

1. Scan the code with the phone camera.
2. At **Sign in to log readings**, sign in with your site account.
3. In **Readings**, enter values in **Now**. **Parameter** names the measurement. **Last** shows the previous reading. **Out of range** appears beside a value outside the limits.
4. Add **Note (optional)** if useful.
5. Use **Add photo (0 of 3)** if you need evidence. Use **Replace photo** or **Remove photo**, followed by the photo number, for an existing photo.
6. Select **Save entry**, or **Save 1 reading** or the button with the number of readings you entered.
7. Wait for **Readings saved**.

![Phone sign-in for equipment P-101.](images/04-phone-login.png)

![A reading outside the limit on a 390-pixel phone.](images/04-phone-entry.png)

### Report a job from the phone

1. On **Readings saved**, select **Raise work order**.
2. Check **Title**.
3. Enter **Description**.
4. Choose **Priority**.
5. Select **Create work order**.

![The phone work order form after saving a reading.](images/04-phone-work-order.png)

### Sign out a phone

1. Open **Profile**.
2. Open **Phone sessions**.
3. Select **Sign out** for the session. An admin can also use **Users & roles**, then **Phone sessions** on your row.

![Phone sessions in Profile.](images/04-phone-sessions.png)

## What happens next

Remembered phone sessions last seven days by default. If you untick the keep-signed-in option, the session ends when the browser closes or after a day. Readings and photos appear in **Log book** history. Reprinting replaces codes. A retired label shows **This tag was replaced** with **Open current tag**.

## Common mistakes

- Check that the phone can reach the public server address before printing a batch.
- Sign in first when the phone asks. A browser on the same PC can open a loopback tag in open mode, where the form asks for **Your name**.
- Replace old labels after reprinting.

## Not in the app yet

A phone cannot reach the default Windows launcher or plain `python run.py` in open mode. Open mode only binds to the computer running it.

Next: [Shift log and handover](05-shift-log-and-handover.md) · [Back to the guide](README.md)
