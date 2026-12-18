# Home

URL: /
Who can open it: admin, ops, rm (a pending account is sent to its own "pending" page instead)

## What it is for

The start page after you sign in. It shows which AI brain the voice agent is running on, a few numbers for the
last 24 hours, and one tile for each page you are allowed to open. It changes nothing; it only links to other pages.

## Sections

### Top bar
- The Eko "Sahayak" logo links back to this page.
- The menu lists the pages: Call console, RM dashboard, Recordings, Agent & model performance, Performance Trends,
  Users, Admin Panel. Links to pages your role cannot open are removed. The Harness (/harness) and Monitor
  (/monitor) pages are not in this menu; open them by their address.
- On the right: your initials and name (links to your Account page, /account), your role (for an RM: "RM" and
  their region), a light/dark switch (remembered in this browser) and **Sign out**.

### Welcome banner
- A greeting with your first name ("Good morning / afternoon / evening").
- A status pill: "Running on <brain> · <model>" (plus "· Whisper mic" when server speech-to-text is set up),
  or "Running on the rules engine (no AI key)" when no AI brain is configured.

### Today at a glance
Four numbers for the last 24 hours, refreshed every 10 seconds:
- **Live calls now**
- **Calls in the last 24 h**
- **Tickets raised**
- **Escalated to RMs**

An RM sees only the calls of their own CSPs; admin and ops see all. If the numbers cannot be loaded the row is hidden.

### Page tiles
One tile per page, each with a short description. Tiles for pages your role cannot open are removed.
- **Call console** ("Start a call"): talk to the agent as a CSP. Admin and ops only.
- **RM dashboard** ("Open queue"): escalations and tickets for your CSPs. Admin, ops, rm.
- **Recordings** ("Open recordings"): real RM–CSP calls from the RMs' phones. Admin, ops, rm.
- **Agent and model performance** ("See performance"): the /ops page. Admin and ops only.
- **Users** ("Manage users"): accounts and roles. Admin only.

## How to ...

### Find a page you need
1. Look at the tiles on the Home page, or the menu in the top bar.
2. If a page is missing, your role cannot open it. Ask an admin to change your role on the Users page.

### Sign out
1. Click **Sign out** at the top right of any page.

### Switch light or dark theme
1. Click the sun/moon button next to your name. The choice is remembered in this browser.

## Filters and links
- `/?denied=1` — the app sends you here when you open a page your role cannot open. A red line then says:
  "You don't have access to that page. Ask an admin if you need it."

## Good to know
- Every page and API needs a signed-in account. A new account has the role "pending" and can only reach its own
  account settings until an admin gives it a role on the Users page.
- The page itself changes no data.
