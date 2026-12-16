# Spare parts

## Who this is for

Supervisors and technicians can browse the parts catalog. Supervisors with installation-wide access can add and edit parts. Administrators can manage units, manage storerooms and delete parts.

## Before you start

Use the same part number your team uses to identify the item. The catalog treats numbers that differ only in capitalisation or spacing as the same number. Choose an active unit for a new part.

## Steps

### Find and edit a part

Open **Spare parts** in Operations. Search by part number, name, manufacturer or manufacturer part number. Use **Category**, **Unit filter** or **Status** to narrow the list, then choose **Apply filters**.

Choose **New part** to add an item or **Edit** to correct an existing entry. Enter a **Part number**, **Name** and **Unit**, then choose **Save**.

### Retire or delete a part

Choose **Retire** to keep an entry in the catalog with Retired status. Use the status filter to find it and choose **Reactivate** to make it active again. Use **Delete** when an entry should be removed altogether.

### Set up units and storerooms

Open **Spare parts setup** in Admin. Choose **Add unit** and enter a code, label and the number of decimal places. Choose **Add storeroom** to create a storage location and select its **Site** and **Area** when applicable. Use **Edit** to correct details, or **Deactivate** to take a unit or storeroom out of use. Their codes stay fixed.

### Check stock and set levels

On **Parts**, the on-hand total includes the storerooms you can see. Choose **Details** for quantities by location and the ten most recent movements. Use **Stock** to search by name or part number, choose a storeroom or show only rows **Below minimum**.

Supervisors can enter a minimum and a suggested reorder quantity in each row and choose **Save levels**. An empty field clears that value. A minimum of zero flags only negative balances. A balance equal to the minimum is sufficient. Saving levels does not change stock or place an order.

### Record a delivery, correction or count

In **Stock**, choose a part and location after selecting an action. Enter quantities in the part's unit and choose **Save**.

- **Receive** adds a positive quantity. Include a delivery reference or note if useful.
- **Adjust** adds or subtracts a signed quantity. Choose a reason such as damage, opening or correction.
- **Count** records the quantity you found, including zero. For example, if the ledger shows eight seals and you count six, the adjustment is −2. A matching count adds no movement.
- **Transfer** moves a positive quantity between two different storerooms you can access. Both sides are recorded together.

Use **Movements** to filter by part, storeroom, kind or UTC date. Each row shows the balance immediately after that change. Correct errors with another movement. Once there is history, the part's unit and its decimal places are fixed. Retire the part to keep its history. A retired part can only be adjusted to zero. Empty a storeroom before deactivating it.

### Review negative balances and integrity

By default a movement can leave negative stock and the screen flags it. An installation-wide administrator can open **Spare parts setup**, select **Block** under **Negative stock** and choose **Save policy**. A refused movement reports the available quantity.

Choose **Check integrity** to compare balances with movement totals and the latest recorded balances. **Rebuild** restores on-hand quantities from the totals. It leaves levels and movement history intact. Investigate any differences still listed after rebuilding.

## What happens next

The parts catalog is shared across the installation. The storeroom list follows your site and area access. Only users with installation-wide access see storerooms without a site.

## Common mistakes

- If a part number is already in use, search for it before creating another entry.
- Choose the site first when assigning a storeroom to an area.
- Choose an active unit when changing a part's unit. Parts already using a deactivated unit keep their unit.

[Back to the guide](README.md)
