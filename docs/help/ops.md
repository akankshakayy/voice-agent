# Agent and model performance

URL: /ops
Who can open it: admin, ops

## What it is for

The live dashboard of the voice agent: how many calls it is taking, what they are about, how they end, how
accurate and fast the AI is, what it costs, and how much RMs had to fix. It refreshes every 4 seconds. Clicking a
call opens its full record, including what the model saw on each turn. The menu calls it
"Agent & model performance".

## Sections

### Top bar controls
- Time range: **Last 24 hours**, **Last 7 days** (default), **Last 30 days**. Applies to every number and chart.
- **▶ Simulate 5 live calls**: plays 5 made-up CSP calls in real time with the free rules engine, so they show as
  ongoing (`POST /api/simulate`, admin and ops). Only test CSPs are used; it refuses if there are none.
- The time of the last update.

### Agent workflow
Tiles: **Total calls** (in/out), **Ongoing now**, **Avg duration** (and median), **Ticket raised** (% of
completed calls), **Escalated to RM** (%), **Not understood** (%), **Solved by agent** (no ticket needed),
**Handled without RM** (%).

### Ongoing calls
Calls in progress: Call number, CSP, direction, intent so far, turns, duration. Click a row to open the call.

### Call volume, Call intent, Call outcome, Call duration
Charts: calls over time (per hour for 24 hours, per day otherwise); the 8 most common issue types; outcomes
(Ticket raised, Solved by agent, Escalated to RM, Not understood, Dropped, No issue); a histogram of call lengths.

### Ticket numbers
Tiles: **Tickets created** (and how many were escalations), **Open**, **In progress**, **Closed / resolved**,
**Avg time to close**, **SLA breached**.

### Recent calls
Table: #, Time, Dir., CSP (and RM), Intent (with confidence), Duration (or "live"), Outcome, Ticket, Ticket status
(with when it was closed). Ticket status updates live when an RM changes it. Click a row to open the call.

### Model performance
Shows the current engine. Tiles: **Intent accuracy** (agent's category vs the one RMs confirmed), **Avg intent
confidence**, **Speech-to-text confidence**, **Latency p50 / p95 (ms)** (and LLM only), **Details captured**,
**Avg turns per call**, **Tokens per call**, **Est. LLM cost** (₹), **Engine errors** (and % of turns that fell
back to the rules engine).
- **Intent accuracy by category**: bars; green at 90% or more, amber 75–89%, red below 75%.
- **Response latency (ms)**: p50 and p95 over time.
- **Most common mix-ups**: agent predicted → RM corrected to, with counts.
- **Engine errors / fallbacks**: the latest errors.

### Learning from RM fixes
Shows the current prompt version. Tiles: **Accepted as-is** (target over 75%), **Correction delta** (target near 0),
**Chars changed**, **Summary fixed**, **Details fixed**, **Category fixed**.
- **By prompt version**: Version (● = current), Calls, Tokens / call, Reviewed, Accepted, Delta.
- **Biggest fixes**: where RMs changed the most (before struck through, after below). Good cases for the test set.

### Call drawer
Opens when you click a call. **Close** closes it.
- CSP, RM, direction and purpose, start, duration, intent, outcome and ticket, escalation reason, brain (and how many
  turns fell back to Rules).
- **Open items (live)**, **Call notes** (summary, Discussed, Decided, Open items, Next steps), **Recording (both
  sides)** if recorded, and the buttons **Copy for WhatsApp**, **Download Word**, **Email the RM**.
- **Transcript & per-turn model data**: each line with speech confidence, intent, latency, brain and model, and
  "fell back to Rules" with the error. Unclear speech (below 75%) is marked.
- **What the model saw**: per turn, the engine, model, prompt version and tokens; what it heard, the context it was
  given, what it decided, the system prompt and the raw output.

## How to ...

### Look at one call in detail
1. Click it in **Ongoing calls** or **Recent calls** (or open `/ops?call=<call number>`).
2. Read the transcript and **What the model saw** to see why it decided what it did.

### Compare prompt versions
1. Pick a time range.
2. In **By prompt version**, compare Accepted and Delta between versions on the same numbers.

### Fill the dashboard with demo traffic
1. Click **▶ Simulate 5 live calls**. The button is disabled for 8 seconds.
2. Watch **Ongoing calls** and **Recent calls**.

## Filters and links
- `/ops?call=<call number>` opens that call's drawer (used by the link in the RM's email).
- Time range: the select in the top bar (not in the URL).

## Good to know
- The page only reads data, except **Simulate**, which creates test calls with made-up CSPs. It never calls a real CSP.
- Intent accuracy only counts tickets where an RM confirmed or corrected the category on the RM dashboard.
- Costs are estimates from token counts.
