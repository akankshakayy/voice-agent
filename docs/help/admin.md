# Admin Panel

URL: /admin
Who can open it: admin

## What it is for

Set-up lists for the recorder app and the integrations: District Coordinators (DCs), employees, the phone numbers
DCs may record, AutoGMap applicant numbers, and RM voice samples (used to tell which voice on a call is the RM).
Every action on this page needs the admin role. The page has its own left sidebar instead of the main menu.

## Sections

The sidebar ("🔧 Eko Admin") switches between five tabs. The header shows the tab's title and **+ Add New**
(hidden on RM Voice Samples). Success and error messages appear at the top for 4 seconds.

### District Coordinators
Search box "Search by name, phone, or region...". Table: **Name**, **Phone**, **Region**, **Status** (Active /
Inactive), **Created By**, **Actions** (**Edit**, **Delete**). 25 rows per page with ← Prev / Next →.
- **+ Add New** opens "Add District Coordinator": **Name \***, **Phone \***, **Email**, **Region**, **Status**,
  then **Add** (`POST /api/dcs`). A phone or email that already exists is refused.
- **Edit** opens "Edit District Coordinator" with the same fields; **Save Changes** (`PATCH /api/dcs/{id}`).

### Employees
Search box "Search by name, phone, or department...". Table: **Name**, **Phone**, **Department**, **Status**,
**Created By**, **Actions** (**Edit**, **Delete**).
- **+ Add New** opens "Add Employee": **Name \***, **Phone \***, **Email**, **Department**, **Status**, then **Add**
  (`POST /api/employees`).
- **Edit** → "Edit Employee", **Save Changes** (`PATCH /api/employees/{id}`).

### Allowed Numbers
The phone numbers a DC's recorder app is allowed to record. Search box "Search by DC name or phone number...".
Table: **DC Name**, **Phone Number**, **Description**, **Added By**, **Actions** (**Delete**). There is no Edit.
- **+ Add New** opens "Add Allowed Number": **District Coordinator \*** (pick a DC), **Phone Number \***,
  **Description**, then **Add** (`POST /api/allowed-numbers`). A number already on that DC's list is refused.
- Rows with no DC ("-" under DC Name) are the shared list that applies to every DC.

### Applicant Numbers
AutoGMap applicant phone numbers.
- A banner: "Last synced: <time> via <api or excel> • Total applicants: N active, M inactive", with **🔄 Refresh**.
- Search box "Search by phone or name...", a status list (**Active Only**, **Inactive Only**, **All**) and
  **📤 Upload Excel**.
- Table: **Phone**, **Name**, **Description**, **Status**, **Added By**, **Date Added**, **Actions** (**Edit**,
  **Delete**). 50 per page.
- **📤 Upload Excel** opens "Upload Applicant Numbers": an Excel file (.xlsx, .xls or .csv) with columns
  **phone**, **name** (optional), **description** (optional); **Upload** shows "Success | Skipped | Errors" with the
  rows that failed (`POST /api/bulk-load/applicant-numbers`).
- **Edit** opens "Edit Applicant Number": Phone (read only), **Name**, **Description**, **Status** (Active /
  Inactive), **Save** (`PUT /api/applicant-numbers/{id}`).

### RM Voice Samples
A note explains: upload 30–60 seconds of the RM talking alone (any audio file, for example a WhatsApp voice note).
The server keeps only a voiceprint (numbers describing the voice) and deletes the audio. On the RM's recorded calls
the matching voice is labelled RM; if neither voice clearly matches, the AI's guess is used.
Table: **RM**, **Phone**, **Voiceprint** ("Saved (N s sample)" or "None"), **Saved** (when and by whom),
**Actions**:
- **Upload sample** / **Replace sample**: pick an audio file; "Making the voiceprint..." then "Voiceprint saved"
  (`POST /api/rms/{id}/voice-sample`). Files over 20 MB are refused. Under the recommended length it is saved with a
  warning that a 30–60 second sample is more reliable.
- **Delete** (only when a voiceprint exists): asks "Delete this RM's voiceprint? Their calls will go back to the
  AI's guess." (`DELETE /api/rms/{id}/voiceprint`).

### Confirm Delete
Deletes on the DC, Employee, Allowed Number and Applicant tabs ask "Delete … ? This action cannot be undone." with
**Cancel** and **Delete**.

## How to ...

### Add a DC
1. Open the **District Coordinators** tab and click **+ Add New**.
2. Fill **Name** and **Phone** (and Email, Region if known).
3. Click **Add**. "Added successfully!" appears and the DC is in the table.

### Add an employee
1. Open **Employees**, click **+ Add New**, fill **Name** and **Phone** (Email, Department optional), click **Add**.

### Allow a phone number for a DC
1. Make sure the DC exists on **District Coordinators**.
2. Open **Allowed Numbers**, click **+ Add New**.
3. Pick the **District Coordinator**, type the **Phone Number** and an optional **Description**, click **Add**.

### Upload applicant numbers from Excel
1. Open **Applicant Numbers**, click **📤 Upload Excel**.
2. Choose the file (columns phone, name, description) and click **Upload**.
3. Read the Success / Skipped / Errors line; the list reloads after 2 seconds.

### Upload an RM voice sample
1. Record 30–60 seconds of the RM speaking alone (a WhatsApp voice note works).
2. Open **RM Voice Samples**, click **Upload sample** (or **Replace sample**) on the RM's row, pick the file.
3. Wait for "Voiceprint saved". The first one can take a minute while the model downloads.

### Remove a DC or employee
1. Click **Delete** on the row and confirm.
2. If they have recordings or recorder-app history they are not deleted: they are marked Inactive and their
   recorder-app upload tokens are revoked, so history keeps their name.

## Filters and links
- Each tab has its own search box; Applicant Numbers also has the Active / Inactive / All list.
- Links: `admin?tab=dcs|employees|allowed-numbers|applicant-numbers|voice-samples` opens that tab (default District
  Coordinators). The Sahayak assistant uses these.

## Good to know
- Only admins can open this page or use any of its actions.
- Deleting an applicant number does not remove it: it is marked Inactive, and can be set Active again with **Edit**.
- Deleting an allowed number removes it for good.
- A voice sample's audio is never stored, only the voiceprint.
- Upload tokens for the recorder app, user roles, integration keys and backups are not on this page.
- Known problems: the **Status** field is ignored when adding a DC or an employee (new ones are always Active),
  and when editing an employee (an employee's status cannot be changed here). **+ Add New** on the Applicant Numbers
  tab does not work; use **📤 Upload Excel**. The shared allowed-number list cannot be added to from this page
  (a DC must be picked). When opened on the laptop at localhost the page calls port 9000.
