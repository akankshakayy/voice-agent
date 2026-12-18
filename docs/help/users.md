# Users

URL: /users
Who can open it: admin

## What it is for

Manage who can use Sahayak and what they can see: set each account's role, link RM accounts to their RM profile,
make one-time password reset links, remove accounts, and create or revoke the upload tokens that the Sahayak
Recorder Sync app on each phone needs. On a brand-new, empty site it can also take in a backup from another Sahayak.

## Sections

### Move data here
Shown only while this site is still empty. Upload a backup made on another Sahayak (on that machine:
`python -m app.backup make`) to bring its accounts, CSPs, calls, tickets and recordings here.
- Pick the file (.gz / .tgz) and click **Upload and replace**. A confirm box warns that everything on this site is
  replaced and you will be signed out; afterwards everyone signs in with their password from the old site.
- It works only once, while the site is empty (`POST /api/admin/restore`, admin only).

### Roles
What each role can do:
- **Admin**: everything, plus changing roles and removing accounts.
- **Ops**: call console, RM dashboard for all RMs, performance dashboard.
- **RM**: RM dashboard for their own CSPs and tickets only.
- **No access**: access taken away by an admin. New accounts no longer need approval: Eko emails start as Ops,
  RMs as RM.

### Users
"N total, M with no access". One row per account: initials, name ("you" on your own row), email with "confirmed"
or "not confirmed", when they joined and last logged in. For an account with no access that claimed an RM profile:
"Says they are RM <name>" (or "Confirmed email matches RM <name>").
- **Role** list: No access, RM, Ops, Admin.
- **RM profile** list: "No RM profile" or one RM.
- **Give access** (only on accounts with no access): makes them RM if an RM profile is picked, otherwise Ops.
- **Save**: saves the role and RM profile (`PATCH /api/users/{id}`).
- **Reset link** (not on your own row): makes a one-time link to set a new password, valid for a limited number of
  minutes. It is shown in the row and copied; send it to the person yourself (`POST /api/users/{id}/reset-link`).
- **Remove** (not on your own row): asks "Remove <name>? They will be signed out and their account deleted."
  (`DELETE /api/users/{id}`).
- Errors show under the row.

### Recorder uploads
"N active". Each phone running the Sahayak Recorder Sync app needs its own upload token. The app sends the dialer's
recordings of Eko-SIM calls every evening. The server address to type into the app is shown.
- Create form: **Recorder type** (RM, District Coordinator, Employee), **Person** (for RM also "Any RM (they choose
  their name in the app)"; for DC and Employee one must be picked, or "Add a DC first" / "Add an employee first"),
  **Label** (e.g. the phone's name), **Create token** (`POST /api/uploader/tokens`).
- After creating: "Token for <name>" (or "Shared token: each RM picks their name in the app") with the token and
  **Copy**. The token is shown only this once.
- Token list: person (or "Any RM/DC/Employee"), label, number of recordings uploaded and last upload, when and by
  whom it was made, "revoked" date if revoked, and **Revoke** (asks first: "That phone will stop uploading until it
  gets a new one."; `DELETE /api/uploader/tokens/{id}`).

## How to ...

### Give a new person access or change a role
1. Find their row under **Users**.
2. Pick the **Role** (and for an RM, the **RM profile**).
3. Click **Save** (or **Give access** for an account with no access).

### Take someone's access away
1. Set their **Role** to "No access" and click **Save**, or click **Remove** to delete the account.

### Create a recorder upload token for a phone
1. Under **Recorder uploads**, choose the **Recorder type**.
2. Choose the person (add DCs and employees first on the Admin Panel, /admin).
3. Type a **Label** such as the phone's name and click **Create token**.
4. Click **Copy** and paste the token into the app on that phone, with the server address shown. It is not shown again.

### Stop a phone from uploading
1. Find its token under **Recorder uploads** and click **Revoke**, then confirm.

### Help someone who forgot their password
1. Click **Reset link** on their row, then send them the copied link yourself. It works once.

## Filters and links
- The page has no filters and reads no URL parameters.

## Good to know
- Only admins can open this page and use its actions.
- An RM role needs an RM profile, and one RM profile can be linked to only one account.
- There must always be at least one admin; you cannot remove your own admin access or delete your own account.
- Existing token values are never shown again, only when created. A lost token is replaced by revoking it and
  creating a new one.
- Removing a DC or employee on the Admin Panel also revokes their upload tokens if they have history.
