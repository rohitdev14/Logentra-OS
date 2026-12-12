# Failure codes and reliability

## Who this is for

Administrators can manage the installation-wide failure-code library. Supervisors and technicians can read it through the API.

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

## What happens next

Active codes without children are selectable while their parent, if any, is active. The demo includes the starter library.

## Common mistakes

- Code names and their dimensions are fixed after creation.
- Move or delete a group's children before deleting the group.

Next: [Glossary](glossary.md) · [Back to the guide](README.md)
