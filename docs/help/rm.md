# RM dashboard

URL: /rm
Who can open it: admin, ops, rm

## What it is for

The RM's work queue for tickets raised by the voice agent. It shows escalations waiting for a call-back, live agent
calls with the RM's CSPs, the CSPs' top issues and every ticket. Opening a ticket lets you read the call transcript,
correct what the agent got wrong and change the ticket's status. The page refreshes every 5 seconds.

## Sections

### Viewing (RM picker)
In the top bar, right side: **Viewing** with a list of RMs and "All RMs", plus the time of the last update.
- An RM is locked to their own queue; the list is greyed out. The server also only returns an RM's own tickets.
- Admin and ops can pick any RM or "All RMs". The last choice is remembered per user in this browser.

### Summary numbers
Six tiles for the RM in view:
- **Open tickets** (open + in progress), with how many are "not yet picked up" (status Open).
- **Escalations pending**: escalated tickets still open or in progress ("need your call-back").
- **SLA overdue**: open tickets past their due time.
- **Closed (7 days)**, with the average hours to close.
- **Agent calls (7 days)**, with the % "handled without you".
- **Live calls now**: calls the agent is on right now.

### Needs your attention
Escalated tickets that are open or in progress, most urgent priority first, then oldest first. The agent escalates
when it did not understand, the CSP asked for the RM, fraud was reported, the caller was angry, or the call dropped
mid-issue. Each card shows the CSP, priority, status, the escalation reason, the issue type, ticket number, age,
a tap-to-call phone link and the SLA. Click a card to open the ticket. "Nothing waiting. 🎉" when empty.

### Live agent calls with your CSPs
Calls in progress: CSP, direction, issue type and how long the call has run. "No calls in progress" when empty.

### Your CSPs' top issues
The six most common issue types over the last 7 days, as bars with counts.

### All tickets
A table: **Ticket**, **Created**, **CSP**, **Issue**, **Priority**, **Status**, **SLA**, **Source**.
- Source is "Escalated" or "Agent" (raised by the agent without escalation).
- SLA shows time left, "overdue <time>", "met" or "closed late".
- 25 rows at a time; **Show more** adds 25. Click a row to open the ticket.

### Ticket drawer
Opens on the right when you click a ticket. **Close** (or a click outside) closes it.
- Header: ticket number, CSP, the agent's category, priority, status, "Escalated" badge.
- **Why escalated** (if escalated).
- CSP, Phone (tap to call), **Agent's category**.
- **Summary**: an editable box with the agent's summary.
- One editable box per detail the agent captured, plus the details this issue type needs that it missed
  ("not captured").
- **Details captured** (%), **Created** with SLA, **Closed** (if closed).
- **Why the agent did this** (folds open): who decided (the AI or a safety rule), the model and prompt version,
  the issue understood and how sure, what the agent was given (CSP, RM, past tickets), and where each detail came
  from. Details heard from unclear speech are amber with "N details to check": check those with the CSP before acting.
- **Update**: **Status** (Open, In progress, Resolved, Closed), **Correct category**, **Add a note (optional)**,
  and **Save**. Save sends the status, category, note, summary and all detail boxes together
  (`PATCH /api/tickets/{id}`, admin, ops and rm; an RM only for their own tickets).
- **Call transcript**: the call, line by line, with speech confidence; unclear CSP lines are marked.
- **History**: every change with time, who made it and the note.

## How to ...

### Update a ticket's status
1. Click the ticket in **Needs your attention** or **All tickets**.
2. Under **Update**, choose the new **Status**.
3. Optionally type a note in **Add a note (optional)**.
4. Click **Save**. The change appears under **History** with your name.

### Correct the agent's summary, details or category
1. Open the ticket.
2. Edit the **Summary** box and any detail box; choose the right one in **Correct category**.
3. Click **Save**. Fixes are kept as corrections and count toward how well the agent is doing
   (a ✓ appears next to "Correct category" once you have set one).

### Call back an escalated CSP
1. In **Needs your attention**, read the reason and the amber details in **Why the agent did this**.
2. Tap the phone link to call.
3. Set **Status** to In progress or Resolved, add a note, and click **Save**.

### See only open tickets of one issue type
1. In **All tickets**, choose "Open" (or "Open + in progress") in the status list.
2. Choose the issue type in "All categories".
3. Type in **Search CSP, ticket no, details…** to narrow further.

## Filters and links
- Status filter: "Open + in progress" (default), "All statuses", "Open", "In progress", "Resolved / closed".
- Category filter: "All categories", each issue type, "Unclassified".
- Search box: matches ticket number, CSP name, CSP code, summary and details.
- Links: `rm?status=open` (or `in_progress`, `resolved,closed`, `open,in_progress`) sets the status filter;
  `rm?ticket=42` opens ticket 42. The Sahayak assistant uses these when you ask it to open something.

## Good to know
- An RM sees and edits only tickets of their own CSPs. Asking for another RM's ticket returns "not found".
- Ticket statuses are only open, in progress, resolved, closed.
- Tickets are not deleted from this page.
- Saving also saves whatever is in the summary and detail boxes, even if you only meant to change the status.
